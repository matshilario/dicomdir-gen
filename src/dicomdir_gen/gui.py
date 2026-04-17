"""Interface gráfica Tkinter para o dicomdir_gen.

Escopo MVP:
- Selecionar pasta de entrada e saída.
- Configurar FileSetID, modo de rewrap e rigor.
- Escanear e listar fatias (tabela com índice, arquivo, InstNum, Z, descrição).
- Definir quais fatias remover (campo de texto "1-10,55-65" ou botões
  "Apenas extremidades").
- Rodar o pipeline em thread de fundo com log em tempo real.

Arquitetura: a GUI é *apenas* view — toda a lógica reside nos módulos
`scan`, `validate`, `rewrap`, `trim`, `fileset`, `cli`. Um `QueueHandler`
do logging bombeia registros para a área de log.
"""

from __future__ import annotations

import argparse
import logging
import queue
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .errors import DicomDirGenError, OverwriteError
from .filtering import classify as classify_sop
from .fileset import build_and_write
from .reorg import plan_layout, sanitize_fileset_id
from .rewrap import diagnose as diagnose_rewrap
from .rewrap import rewrap_series
from .scan import scan_directory
from .trim import apply_trim, list_slices, parse_index_spec, uniformity_report
from .validate import validate_series


def _require_tk():
    """Importa tkinter sob demanda para que o módulo seja importável em
    sistemas sem o pacote `python3-tk` (CI headless, WSL mínimo)."""
    try:
        import tkinter as tk  # noqa: F401
        from tkinter import filedialog, messagebox, ttk  # noqa: F401
        return tk
    except ImportError as exc:
        raise RuntimeError(
            "tkinter não está disponível. Em Debian/Ubuntu instale com: "
            "sudo apt install python3-tk"
        ) from exc


# ---------------------------------------------------------------------------
# Logging → GUI
# ---------------------------------------------------------------------------

class _QueueLogHandler(logging.Handler):
    def __init__(self, q: "queue.Queue[str]"):
        super().__init__()
        self.q = q
        self.setFormatter(logging.Formatter("%(levelname)s %(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        self.q.put(self.format(record))


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

@dataclass
class ScanCache:
    instances: list
    views: list
    descriptions: dict


class DicomdirGenApp:
    def __init__(self, root) -> None:
        tk = _require_tk()
        self.tk = tk
        self.root = root
        self.root.title(f"dicomdir-gen {__version__} — Gerador de DICOMDIR para TPS")
        self.root.geometry("980x720")

        self.log_queue: "queue.Queue[str]" = queue.Queue()
        self._install_log_handler()

        self.input_var = tk.StringVar()
        self.output_var = tk.StringVar()
        self.fileset_id_var = tk.StringVar(value="DICOMDIR_CT")
        self.rewrap_var = tk.StringVar(value="auto")
        self.strict_var = tk.BooleanVar(value=True)
        self.overwrite_var = tk.StringVar(value="backup")
        self.trim_remove_var = tk.StringVar(value="")

        self.scan_cache: ScanCache | None = None
        self.worker: threading.Thread | None = None

        self._build_ui()
        self._poll_log_queue()

    def _install_log_handler(self) -> None:
        root_log = logging.getLogger()
        root_log.setLevel(logging.INFO)
        for h in list(root_log.handlers):
            root_log.removeHandler(h)
        root_log.addHandler(_QueueLogHandler(self.log_queue))

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        import tkinter as tk
        from tkinter import ttk
        pad = {"padx": 6, "pady": 3}

        top = ttk.LabelFrame(self.root, text="Entrada / Saída")
        top.pack(fill="x", padx=8, pady=(8, 4))

        ttk.Label(top, text="Pasta de entrada:").grid(row=0, column=0, sticky="w", **pad)
        ttk.Entry(top, textvariable=self.input_var).grid(row=0, column=1, sticky="ew", **pad)
        ttk.Button(top, text="Procurar...", command=self._choose_input).grid(row=0, column=2, **pad)

        ttk.Label(top, text="Pasta de saída:").grid(row=1, column=0, sticky="w", **pad)
        ttk.Entry(top, textvariable=self.output_var).grid(row=1, column=1, sticky="ew", **pad)
        ttk.Button(top, text="Procurar...", command=self._choose_output).grid(row=1, column=2, **pad)

        top.columnconfigure(1, weight=1)

        opts = ttk.LabelFrame(self.root, text="Opções")
        opts.pack(fill="x", padx=8, pady=4)

        ttk.Label(opts, text="FileSet ID:").grid(row=0, column=0, sticky="w", **pad)
        ttk.Entry(opts, textvariable=self.fileset_id_var, width=20).grid(row=0, column=1, sticky="w", **pad)

        ttk.Label(opts, text="Rewrap (SC→CT):").grid(row=0, column=2, sticky="w", **pad)
        ttk.Combobox(opts, textvariable=self.rewrap_var, values=["auto", "never"],
                     state="readonly", width=8).grid(row=0, column=3, sticky="w", **pad)

        ttk.Label(opts, text="Overwrite:").grid(row=0, column=4, sticky="w", **pad)
        ttk.Combobox(opts, textvariable=self.overwrite_var, values=["backup", "replace", "fail"],
                     state="readonly", width=8).grid(row=0, column=5, sticky="w", **pad)

        ttk.Checkbutton(opts, text="Validação estrita", variable=self.strict_var
                        ).grid(row=0, column=6, sticky="w", **pad)

        scan_row = ttk.Frame(self.root)
        scan_row.pack(fill="x", padx=8, pady=(4, 0))
        ttk.Button(scan_row, text="1. Escanear pasta", command=self._on_scan).pack(side="left")
        self.scan_summary = ttk.Label(scan_row, text="", foreground="#555")
        self.scan_summary.pack(side="left", padx=12)

        slices_frame = ttk.LabelFrame(self.root, text="Fatias encontradas")
        slices_frame.pack(fill="both", expand=True, padx=8, pady=4)

        cols = ("idx", "file", "inst", "z", "desc")
        self.tree = ttk.Treeview(slices_frame, columns=cols, show="headings", height=10)
        for c, label, w, anchor in (
            ("idx", "#", 50, "e"),
            ("file", "Arquivo", 200, "w"),
            ("inst", "InstNum", 80, "e"),
            ("z", "Z (mm)", 100, "e"),
            ("desc", "Descrição", 340, "w"),
        ):
            self.tree.heading(c, text=label)
            self.tree.column(c, width=w, anchor=anchor)
        vsb = ttk.Scrollbar(slices_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        slices_frame.columnconfigure(0, weight=1)
        slices_frame.rowconfigure(0, weight=1)

        trim_row = ttk.LabelFrame(self.root, text="Trim (remover fatias)")
        trim_row.pack(fill="x", padx=8, pady=4)
        ttk.Label(trim_row, text="Índices a remover:").grid(row=0, column=0, sticky="w", **pad)
        ttk.Entry(trim_row, textvariable=self.trim_remove_var).grid(row=0, column=1, sticky="ew", **pad)
        ttk.Button(trim_row, text="Usar seleção da tabela",
                   command=self._use_tree_selection).grid(row=0, column=2, **pad)
        ttk.Button(trim_row, text="Limpar", command=lambda: self.trim_remove_var.set("")
                   ).grid(row=0, column=3, **pad)
        trim_row.columnconfigure(1, weight=1)

        bottom = ttk.Frame(self.root)
        bottom.pack(fill="x", padx=8, pady=4)
        self.run_btn = ttk.Button(bottom, text="2. Gerar DICOMDIR", command=self._on_run)
        self.run_btn.pack(side="left")
        self.progress = ttk.Progressbar(bottom, mode="indeterminate", length=160)
        self.progress.pack(side="left", padx=10)

        log_frame = ttk.LabelFrame(self.root, text="Log")
        log_frame.pack(fill="both", expand=True, padx=8, pady=(4, 8))
        self.log_text = tk.Text(log_frame, height=10, wrap="none", font=("Courier", 9))
        lsb = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=lsb.set, state="disabled")
        self.log_text.grid(row=0, column=0, sticky="nsew")
        lsb.grid(row=0, column=1, sticky="ns")
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)

    # ---------------------------------------------------------- event handlers
    def _choose_input(self) -> None:
        from tkinter import filedialog
        p = filedialog.askdirectory(title="Pasta da tomografia")
        if not p:
            return
        self.input_var.set(p)
        if not self.output_var.get():
            self.output_var.set(str(Path(p).parent / (Path(p).name + "_dicomdir")))

    def _choose_output(self) -> None:
        from tkinter import filedialog
        p = filedialog.askdirectory(title="Pasta de saída")
        if p:
            self.output_var.set(p)

    def _on_scan(self) -> None:
        from tkinter import messagebox
        path = Path(self.input_var.get() or "")
        if not path.is_dir():
            messagebox.showerror("dicomdir-gen", "Selecione uma pasta de entrada válida.")
            return
        self._clear_tree()
        self._log(f"Escaneando {path}...")
        self._run_in_thread(self._scan_worker, path)

    def _scan_worker(self, path: Path) -> None:
        from tkinter import messagebox
        import pydicom
        try:
            instances = scan_directory(path)
        except DicomDirGenError as exc:
            self._ui(lambda: messagebox.showerror("dicomdir-gen", str(exc)))
            return
        descriptions: dict[Path, str] = {}
        for inst in instances:
            try:
                ds = pydicom.dcmread(str(inst.path), stop_before_pixels=True,
                                     specific_tags=["SeriesDescription"])
                descriptions[inst.path] = str(getattr(ds, "SeriesDescription", "") or "")
            except Exception:
                descriptions[inst.path] = ""
        views = list_slices(instances, descriptions)
        self.scan_cache = ScanCache(instances, views, descriptions)
        self._ui(lambda: self._populate_tree(views))

    def _populate_tree(self, views) -> None:
        for v in views:
            z = f"{v.z_mm:+.2f}" if v.z_mm is not None else "—"
            ino = str(v.instance_number) if v.instance_number is not None else "—"
            self.tree.insert(
                "", "end", iid=str(v.index),
                values=(v.index, v.path.name, ino, z, v.series_description or ""),
            )
        if views and views[0].z_mm is not None and views[-1].z_mm is not None:
            zrange = abs(views[-1].z_mm - views[0].z_mm)
            self.scan_summary.configure(
                text=f"{len(views)} fatias · Z de {views[0].z_mm:+.1f} a {views[-1].z_mm:+.1f} mm (Δ {zrange:.1f} mm)"
            )
        else:
            self.scan_summary.configure(text=f"{len(views)} fatias")
        if views:
            self._suggest_fileset_id(views)

    def _suggest_fileset_id(self, views) -> None:
        if self.fileset_id_var.get() not in ("", "DICOMDIR_CT"):
            return
        if not self.scan_cache:
            return
        inst = self.scan_cache.instances[0]
        suffix = inst.series_instance_uid.rsplit(".", 1)[-1][-4:]
        if suffix:
            self.fileset_id_var.set(sanitize_fileset_id(f"CT_{suffix}"))

    def _clear_tree(self) -> None:
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        self.scan_summary.configure(text="")

    def _use_tree_selection(self) -> None:
        from tkinter import messagebox
        sel = sorted(int(iid) for iid in self.tree.selection())
        if not sel:
            messagebox.showinfo("dicomdir-gen",
                                "Selecione as fatias na tabela (Ctrl+clique, Shift+clique).")
            return
        self.trim_remove_var.set(_compact_ranges(sel))

    def _on_run(self) -> None:
        from tkinter import messagebox
        if self.worker and self.worker.is_alive():
            return
        if not self.scan_cache:
            messagebox.showwarning("dicomdir-gen", "Escaneie a pasta primeiro.")
            return
        output = Path(self.output_var.get() or "")
        if not output:
            messagebox.showerror("dicomdir-gen", "Defina a pasta de saída.")
            return
        self.run_btn.configure(state="disabled")
        self.progress.start(12)
        self._run_in_thread(self._run_pipeline)

    def _run_pipeline(self) -> None:
        from tkinter import messagebox
        try:
            self._pipeline_body()
        except OverwriteError as exc:
            self._ui(lambda: messagebox.showerror("dicomdir-gen", f"{exc}"))
        except DicomDirGenError as exc:
            self._ui(lambda: messagebox.showerror("dicomdir-gen", f"Falha: {exc}"))
        except Exception as exc:  # noqa: BLE001
            logging.exception("erro")
            self._ui(lambda: messagebox.showerror("dicomdir-gen",
                                                  f"Erro inesperado: {exc}"))
        finally:
            self._ui(lambda: (self.progress.stop(), self.run_btn.configure(state="normal")))

    def _pipeline_body(self) -> None:
        from tkinter import messagebox
        assert self.scan_cache is not None
        cache = self.scan_cache

        instances = cache.instances

        # Passo 1: classificar por SOP Class e resolver mix.
        classification = classify_sop(instances)
        if classification.is_mixed or classification.dropped:
            self._log("Classificação por SOP Class:")
            for line in classification.summary_lines():
                self._log(f"  - {line}")

            decision = self._ask_mix_resolution(classification)
            if decision == "cancel":
                self._log("Cancelado pelo usuário.")
                return
            instances = classification.kept_ct[:]
            if decision == "convert_sc" and classification.kept_sc:
                instances += classification.kept_sc
                # Força rewrap mesmo que o usuário tenha setado 'never' — a
                # pergunta já foi feita agora.
                self.rewrap_var.set("auto")

        if not instances:
            self._ui(lambda: messagebox.showerror(
                "dicomdir-gen",
                "Nenhuma instância CT ou Secondary Capture na pasta."))
            return

        views = list_slices(instances, cache.descriptions)
        remove_spec = self.trim_remove_var.get().strip()
        if remove_spec:
            try:
                to_remove = parse_index_spec(remove_spec, len(views))
            except ValueError as exc:
                self._ui(lambda: messagebox.showerror("dicomdir-gen",
                                                     f"Expressão de trim inválida: {exc}"))
                return
            keep = set(range(1, len(views) + 1)) - to_remove
            instances = apply_trim(instances, keep, views)
            self._log(f"Trim: mantendo {len(instances)} de {len(views)} fatias.")
            if instances and instances[0].image_orientation_patient:
                info = uniformity_report(instances, instances[0].image_orientation_patient)
                if not info.get("uniform", True):
                    self._log(
                        f"AVISO: espaçamento não-uniforme após trim "
                        f"(min={info['min']} max={info['max']}). TPS pode recusar."
                    )

        rewrap_mode = self.rewrap_var.get()
        output = Path(self.output_var.get())
        output.mkdir(parents=True, exist_ok=True)

        # Primeira validação
        report = validate_series(instances, strict=self.strict_var.get())
        needs_rewrap = any(
            i.code == "E005" and "1.2.840.10008.5.1.4.1.1.7" in i.message for i in report.fatal
        )
        if needs_rewrap and rewrap_mode == "auto":
            diag = diagnose_rewrap(instances)
            if diag.is_candidate:
                rewrap_dir = output / "CT_rewrapped"
                self._log(f"Reconstruindo série como CT Image Storage em {rewrap_dir}...")
                rewrap_series(instances, rewrap_dir)
                instances = scan_directory(rewrap_dir)
                report = validate_series(instances, strict=self.strict_var.get())

        if report.fatal:
            msg = "\n".join(f"  {i.code}: {i.message}" for i in report.fatal[:8])
            self._log("Validação falhou:\n" + msg)
            self._ui(lambda: messagebox.showerror(
                "dicomdir-gen",
                "Validação falhou. Veja o log para detalhes."))
            return

        fileset_id = sanitize_fileset_id(self.fileset_id_var.get() or "DICOMDIR_CT")
        layout = plan_layout(report.filtered)
        dicomdir_path = build_and_write(
            instances=report.filtered,
            layout=layout,
            fileset_id=fileset_id,
            output_root=output,
            overwrite=self.overwrite_var.get(),
        )
        size_kb = dicomdir_path.stat().st_size / 1024
        self._log(f"DICOMDIR gerado: {dicomdir_path} ({size_kb:.1f} KB)")
        self._ui(lambda: messagebox.showinfo(
            "dicomdir-gen",
            f"DICOMDIR gerado em:\n{dicomdir_path}\n\n"
            f"{len(report.filtered)} fatias empacotadas.\n"
            f"Copie a pasta de saída inteira para a mídia de importação do TPS."
        ))

    def _ask_mix_resolution(self, cls) -> str:
        """Janela modal explicando o mix e oferecendo ações claras.

        Retorna 'ct_only', 'convert_sc' ou 'cancel'.
        """
        import tkinter as tk
        from tkinter import ttk
        result = {"choice": "cancel"}

        def set_choice(c):
            result["choice"] = c
            dlg.destroy()

        def build():
            nonlocal dlg
            dlg = tk.Toplevel(self.root)
            dlg.title("Conteúdo misto detectado")
            dlg.transient(self.root)
            dlg.grab_set()
            dlg.geometry("600x360")
            frm = ttk.Frame(dlg, padding=12)
            frm.pack(fill="both", expand=True)
            ttk.Label(
                frm, justify="left", wraplength=560,
                text=(
                    "A pasta selecionada contém arquivos DICOM de tipos diferentes. "
                    "O DICOMDIR para importação no TPS (Monaco) aceita apenas uma "
                    "série CT. Escolha como proceder:"
                ),
            ).pack(anchor="w")
            text = tk.Text(frm, height=10, wrap="word", font=("Courier", 9))
            text.pack(fill="both", expand=True, pady=(8, 8))
            for line in cls.summary_lines():
                text.insert("end", f"• {line}\n")
            text.configure(state="disabled")

            btns = ttk.Frame(frm)
            btns.pack(fill="x")
            if cls.kept_ct:
                ttk.Button(
                    btns, text=f"Usar apenas os {len(cls.kept_ct)} CT",
                    command=lambda: set_choice("ct_only"),
                ).pack(side="left", padx=4)
            if cls.kept_sc:
                lbl = "Converter SC → CT"
                if cls.kept_ct:
                    lbl += f" e juntar aos {len(cls.kept_ct)} CT existentes"
                ttk.Button(
                    btns, text=lbl,
                    command=lambda: set_choice("convert_sc"),
                ).pack(side="left", padx=4)
            ttk.Button(btns, text="Cancelar",
                       command=lambda: set_choice("cancel")).pack(side="right")
            self.root.wait_window(dlg)

        dlg = None
        event = threading.Event()

        def runner():
            build()
            event.set()

        self.root.after(0, runner)
        event.wait()
        return result["choice"]

    # --------------------------------------------------------------- helpers
    def _run_in_thread(self, fn, *args) -> None:
        self.worker = threading.Thread(target=fn, args=args, daemon=True)
        self.worker.start()

    def _ui(self, fn) -> None:
        self.root.after(0, fn)

    def _log(self, msg: str) -> None:
        self.log_queue.put(msg)

    def _poll_log_queue(self) -> None:
        while True:
            try:
                msg = self.log_queue.get_nowait()
            except queue.Empty:
                break
            self.log_text.configure(state="normal")
            self.log_text.insert("end", msg + "\n")
            self.log_text.see("end")
            self.log_text.configure(state="disabled")
        self.root.after(120, self._poll_log_queue)


def _compact_ranges(ns: list[int]) -> str:
    if not ns:
        return ""
    parts: list[str] = []
    start = prev = ns[0]
    for n in ns[1:]:
        if n == prev + 1:
            prev = n
            continue
        parts.append(str(start) if start == prev else f"{start}-{prev}")
        start = prev = n
    parts.append(str(start) if start == prev else f"{start}-{prev}")
    return ",".join(parts)


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(prog="dicomdir-gen-gui", description="GUI do dicomdir-gen."
                            ).parse_args(argv)
    tk = _require_tk()
    from tkinter import ttk
    root = tk.Tk()
    try:
        ttk.Style().theme_use("clam")
    except tk.TclError:
        pass
    DicomdirGenApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
