"""Interface gráfica Tkinter do dicomdir_gen — layout em 3 passos.

Princípio de UX: *progressive disclosure*. Só o Passo 1 fica habilitado
ao abrir; 2 e 3 habilitam após o scan. Opções avançadas ficam
colapsadas. Barra de status no rodapé resume o estado atual.

Toda a lógica vive nos módulos `scan`, `validate`, `rewrap`, `trim`,
`fileset`, `filtering`; esta GUI é apenas view + cola.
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
    classification: object


class DicomdirGenApp:
    PAD = {"padx": 8, "pady": 4}

    def __init__(self, root) -> None:
        tk = _require_tk()
        self.tk = tk
        self.root = root
        self.root.title(f"dicomdir-gen {__version__}")
        self.root.geometry("920x780")
        self.root.minsize(820, 680)

        self.log_queue: "queue.Queue[str]" = queue.Queue()
        self._install_log_handler()

        # state
        self.input_var = tk.StringVar()
        self.output_var = tk.StringVar()
        self.fileset_id_var = tk.StringVar(value="")
        self.rewrap_var = tk.StringVar(value="auto")
        self.strict_var = tk.BooleanVar(value=True)
        self.overwrite_var = tk.StringVar(value="backup")
        self.trim_remove_var = tk.StringVar(value="")
        self.status_var = tk.StringVar(value="Pronto. Comece pelo Passo 1.")
        self.scan_summary_var = tk.StringVar(value="Nenhuma pasta escaneada.")
        self.trim_summary_var = tk.StringVar(value="")

        self.scan_cache: ScanCache | None = None
        self.worker: threading.Thread | None = None
        self._advanced_visible = False

        self._build_ui()
        self.trim_remove_var.trace_add("write", lambda *a: self._update_trim_summary())
        self.input_var.trace_add("write", lambda *a: self._auto_fill_output())
        self._poll_log_queue()

    # ----------------------------------------------------- infra de logging
    def _install_log_handler(self) -> None:
        root_log = logging.getLogger()
        root_log.setLevel(logging.INFO)
        for h in list(root_log.handlers):
            root_log.removeHandler(h)
        root_log.addHandler(_QueueLogHandler(self.log_queue))

    # ---------------------------------------------------------------- layout
    def _build_ui(self) -> None:
        import tkinter as tk
        from tkinter import ttk

        style = ttk.Style()
        style.configure("Step.TLabelframe.Label", font=("TkDefaultFont", 11, "bold"))
        style.configure("Primary.TButton", font=("TkDefaultFont", 10, "bold"))
        style.configure("Status.TLabel", background="#eaeaea", padding=6)
        style.configure("Hint.TLabel", foreground="#555")
        style.configure("Summary.TLabel", foreground="#0a6", font=("TkDefaultFont", 9, "bold"))

        root_frame = ttk.Frame(self.root)
        root_frame.pack(fill="both", expand=True)

        header = ttk.Frame(root_frame, padding=(12, 8))
        header.pack(fill="x")
        ttk.Label(header, text="dicomdir-gen",
                  font=("TkDefaultFont", 14, "bold")).pack(anchor="w")
        ttk.Label(header,
                  text="Gera DICOMDIR padrão a partir de uma série CT solta, para importação em TPS de radioterapia.",
                  style="Hint.TLabel").pack(anchor="w")

        body = ttk.Frame(root_frame, padding=(8, 0))
        body.pack(fill="both", expand=True)

        self._build_step1(body)
        self._build_step2(body)
        self._build_step3(body)
        self._build_log(body)

        status = ttk.Label(root_frame, textvariable=self.status_var,
                           style="Status.TLabel", anchor="w")
        status.pack(fill="x", side="bottom")

        self._enable_step(2, False)
        self._enable_step(3, False)

    # ------------------------------------------------------------- Step 1
    def _build_step1(self, parent) -> None:
        import tkinter as tk
        from tkinter import ttk

        frm = ttk.LabelFrame(parent, text=" 1 · Selecionar pasta da tomografia ",
                             style="Step.TLabelframe", padding=10)
        frm.pack(fill="x", pady=(6, 4))

        ttk.Label(frm,
                  text="Escolha a pasta onde estão os arquivos DICOM da tomografia.",
                  style="Hint.TLabel").grid(row=0, column=0, columnspan=3, sticky="w")

        ttk.Entry(frm, textvariable=self.input_var).grid(row=1, column=0, columnspan=2,
                                                         sticky="ew", pady=(6, 4))
        ttk.Button(frm, text="Escolher pasta...",
                   command=self._choose_input).grid(row=1, column=2, padx=(8, 0), pady=(6, 4))

        self.scan_btn = ttk.Button(frm, text="▶  Escanear fatias", style="Primary.TButton",
                                   command=self._on_scan)
        self.scan_btn.grid(row=2, column=0, sticky="w")

        ttk.Label(frm, textvariable=self.scan_summary_var,
                  style="Summary.TLabel").grid(row=2, column=1, columnspan=2,
                                                sticky="w", padx=(12, 0))

        frm.columnconfigure(0, weight=1)
        frm.columnconfigure(1, weight=1)
        self.step1_frame = frm

    # ------------------------------------------------------------- Step 2
    def _build_step2(self, parent) -> None:
        import tkinter as tk
        from tkinter import ttk

        frm = ttk.LabelFrame(parent, text=" 2 · Revisar e reduzir fatias (opcional) ",
                             style="Step.TLabelframe", padding=10)
        frm.pack(fill="both", expand=True, pady=4)

        ttk.Label(frm,
                  text="A tabela lista as fatias ordenadas pela posição Z. "
                       "Se quiser reduzir a série, preencha os índices a remover "
                       "(ex.: '1-10,55-65') ou selecione linhas e clique em 'Usar seleção'.",
                  style="Hint.TLabel", wraplength=860, justify="left"
                  ).pack(anchor="w")

        table_holder = ttk.Frame(frm)
        table_holder.pack(fill="both", expand=True, pady=(6, 4))
        cols = ("idx", "file", "inst", "z", "desc")
        self.tree = ttk.Treeview(table_holder, columns=cols, show="headings", height=10)
        for c, label, w, anchor in (
            ("idx", "#", 50, "e"),
            ("file", "Arquivo", 200, "w"),
            ("inst", "InstNum", 80, "e"),
            ("z", "Z (mm)", 90, "e"),
            ("desc", "Descrição", 380, "w"),
        ):
            self.tree.heading(c, text=label)
            self.tree.column(c, width=w, anchor=anchor)
        vsb = ttk.Scrollbar(table_holder, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        table_holder.columnconfigure(0, weight=1)
        table_holder.rowconfigure(0, weight=1)

        trim_row = ttk.Frame(frm)
        trim_row.pack(fill="x", pady=(4, 2))
        ttk.Label(trim_row, text="Remover índices:").pack(side="left")
        self.trim_entry = ttk.Entry(trim_row, textvariable=self.trim_remove_var)
        self.trim_entry.pack(side="left", fill="x", expand=True, padx=(6, 6))
        ttk.Button(trim_row, text="Usar seleção",
                   command=self._use_tree_selection).pack(side="left")
        ttk.Button(trim_row, text="Limpar",
                   command=lambda: self.trim_remove_var.set("")).pack(side="left", padx=(4, 0))

        ttk.Label(frm, textvariable=self.trim_summary_var,
                  style="Summary.TLabel").pack(anchor="w", pady=(2, 0))

        self.step2_frame = frm

    # ------------------------------------------------------------- Step 3
    def _build_step3(self, parent) -> None:
        import tkinter as tk
        from tkinter import ttk

        frm = ttk.LabelFrame(parent, text=" 3 · Gerar DICOMDIR ",
                             style="Step.TLabelframe", padding=10)
        frm.pack(fill="x", pady=4)

        ttk.Label(frm,
                  text="Escolha onde salvar a pasta com DICOMDIR pronta para o TPS.",
                  style="Hint.TLabel").grid(row=0, column=0, columnspan=3, sticky="w")

        ttk.Label(frm, text="Pasta de saída:").grid(row=1, column=0, sticky="w", pady=(6, 2))
        ttk.Entry(frm, textvariable=self.output_var).grid(row=1, column=1, sticky="ew",
                                                          padx=(6, 0), pady=(6, 2))
        ttk.Button(frm, text="Escolher...",
                   command=self._choose_output).grid(row=1, column=2, padx=(8, 0), pady=(6, 2))

        ttk.Label(frm, text="Nome do File-set:").grid(row=2, column=0, sticky="w", pady=2)
        ttk.Entry(frm, textvariable=self.fileset_id_var).grid(row=2, column=1, sticky="ew",
                                                              padx=(6, 0), pady=2)
        ttk.Label(frm, text="(até 16 chars A-Z 0-9 _)",
                  style="Hint.TLabel").grid(row=2, column=2, sticky="w", padx=(8, 0), pady=2)

        self.adv_toggle = ttk.Button(frm, text="▸ Opções avançadas",
                                     command=self._toggle_advanced)
        self.adv_toggle.grid(row=3, column=0, columnspan=3, sticky="w", pady=(8, 0))

        self.adv_frame = ttk.Frame(frm)
        # conteúdo de opções avançadas
        ttk.Label(self.adv_frame, text="Conversão Secondary Capture → CT:"
                  ).grid(row=0, column=0, sticky="w", pady=2)
        ttk.Combobox(self.adv_frame, textvariable=self.rewrap_var,
                     values=["auto", "never"], state="readonly", width=8
                     ).grid(row=0, column=1, sticky="w", padx=(6, 16), pady=2)
        ttk.Label(self.adv_frame,
                  text="'auto' reconstrói imagens de Onis/SC automaticamente.",
                  style="Hint.TLabel").grid(row=0, column=2, sticky="w", pady=2)

        ttk.Label(self.adv_frame, text="Se DICOMDIR já existe:"
                  ).grid(row=1, column=0, sticky="w", pady=2)
        ttk.Combobox(self.adv_frame, textvariable=self.overwrite_var,
                     values=["backup", "replace", "fail"], state="readonly", width=8
                     ).grid(row=1, column=1, sticky="w", padx=(6, 16), pady=2)
        ttk.Label(self.adv_frame,
                  text="'backup' renomeia o antigo com timestamp.",
                  style="Hint.TLabel").grid(row=1, column=2, sticky="w", pady=2)

        ttk.Checkbutton(self.adv_frame,
                        text="Validação estrita (bloqueia se algo fora do padrão)",
                        variable=self.strict_var).grid(row=2, column=0, columnspan=3,
                                                       sticky="w", pady=(4, 0))
        self.adv_frame.columnconfigure(2, weight=1)

        run_row = ttk.Frame(frm)
        run_row.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(10, 0))
        self.run_btn = ttk.Button(run_row, text="▶  Gerar DICOMDIR",
                                  style="Primary.TButton", command=self._on_run)
        self.run_btn.pack(side="left")
        self.progress = ttk.Progressbar(run_row, mode="indeterminate", length=180)
        self.progress.pack(side="left", padx=10)

        frm.columnconfigure(1, weight=1)
        self.step3_frame = frm

    def _toggle_advanced(self) -> None:
        if self._advanced_visible:
            self.adv_frame.grid_forget()
            self.adv_toggle.configure(text="▸ Opções avançadas")
        else:
            self.adv_frame.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(4, 0))
            self.adv_toggle.configure(text="▾ Opções avançadas")
        self._advanced_visible = not self._advanced_visible

    # ----------------------------------------------------------------- Log
    def _build_log(self, parent) -> None:
        import tkinter as tk
        from tkinter import ttk

        frm = ttk.LabelFrame(parent, text=" Log ", padding=6)
        frm.pack(fill="both", expand=False, pady=(4, 6))
        self.log_text = tk.Text(frm, height=8, wrap="none", font=("Courier", 9))
        lsb = ttk.Scrollbar(frm, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=lsb.set, state="disabled")
        self.log_text.grid(row=0, column=0, sticky="nsew")
        lsb.grid(row=0, column=1, sticky="ns")
        frm.columnconfigure(0, weight=1)
        frm.rowconfigure(0, weight=1)

    # ----------------------------------------------------------- enable/disable
    def _enable_step(self, n: int, enabled: bool) -> None:
        frm = getattr(self, f"step{n}_frame", None)
        if frm is None:
            return
        state = "normal" if enabled else "disabled"
        for child in self._all_descendants(frm):
            try:
                child.configure(state=state)
            except Exception:
                pass

    def _all_descendants(self, widget):
        for c in widget.winfo_children():
            yield c
            yield from self._all_descendants(c)

    # ------------------------------------------------------- event handlers
    def _choose_input(self) -> None:
        from tkinter import filedialog
        p = filedialog.askdirectory(title="Pasta da tomografia")
        if p:
            self.input_var.set(p)

    def _auto_fill_output(self) -> None:
        if self.input_var.get() and not self.output_var.get():
            p = Path(self.input_var.get())
            self.output_var.set(str(p.parent / (p.name + "_dicomdir")))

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
        self.status_var.set(f"Escaneando {path}...")
        self._log(f"Escaneando {path}...")
        self.scan_btn.configure(state="disabled")
        self._run_in_thread(self._scan_worker, path)

    def _scan_worker(self, path: Path) -> None:
        from tkinter import messagebox
        import pydicom
        try:
            instances = scan_directory(path)
        except DicomDirGenError as exc:
            self._ui(lambda: (
                messagebox.showerror("dicomdir-gen", str(exc)),
                self.scan_btn.configure(state="normal"),
                self.status_var.set("Pronto. Erro no scan."),
            ))
            return
        descriptions: dict[Path, str] = {}
        for inst in instances:
            try:
                ds = pydicom.dcmread(str(inst.path), stop_before_pixels=True,
                                     specific_tags=["SeriesDescription"])
                descriptions[inst.path] = str(getattr(ds, "SeriesDescription", "") or "")
            except Exception:
                descriptions[inst.path] = ""
        classification = classify_sop(instances)
        usable = classification.kept_ct + classification.kept_sc
        views = list_slices(usable, descriptions)
        self.scan_cache = ScanCache(usable, views, descriptions, classification)
        self._ui(lambda: self._after_scan(views, classification, instances))

    def _after_scan(self, views, classification, all_instances) -> None:
        n_total = len(all_instances)
        n_usable = len(views)
        lines = [f"{n_total} arquivo(s) DICOM no total"]
        if classification.kept_ct:
            lines.append(f"{len(classification.kept_ct)} CT")
        if classification.kept_sc:
            lines.append(f"{len(classification.kept_sc)} SC (para converter)")
        if classification.dropped:
            lines.append(f"{classification.total_dropped} outro(s) ignorado(s)")
        self.scan_summary_var.set("  ·  ".join(lines))

        for v in views:
            z = f"{v.z_mm:+.2f}" if v.z_mm is not None else "—"
            ino = str(v.instance_number) if v.instance_number is not None else "—"
            self.tree.insert(
                "", "end", iid=str(v.index),
                values=(v.index, v.path.name, ino, z, v.series_description or ""),
            )

        if views and views[0].z_mm is not None and views[-1].z_mm is not None:
            zrange = abs(views[-1].z_mm - views[0].z_mm)
            self._log(
                f"Scan OK: {n_usable} fatias, Z de {views[0].z_mm:+.1f} a {views[-1].z_mm:+.1f} mm "
                f"(Δ {zrange:.1f} mm)."
            )
        if classification.dropped:
            self._log("SOP Classes ignoradas:")
            for line in classification.summary_lines():
                if "ignorado" in line:
                    self._log(f"  - {line}")

        self._suggest_fileset_id()
        self._update_trim_summary()
        self._enable_step(2, True)
        self._enable_step(3, True)
        self.scan_btn.configure(state="normal")
        if n_usable == 0:
            self.status_var.set("Nenhuma fatia usável — veja o log.")
        else:
            self.status_var.set(
                f"Scan OK. Passo 2 opcional; clique em 'Gerar DICOMDIR' quando pronto."
            )

    def _suggest_fileset_id(self) -> None:
        if self.fileset_id_var.get():
            return
        if not self.scan_cache or not self.scan_cache.instances:
            return
        inst = self.scan_cache.instances[0]
        suffix = inst.series_instance_uid.rsplit(".", 1)[-1][-4:]
        if suffix:
            self.fileset_id_var.set(sanitize_fileset_id(f"CT_{suffix}"))

    def _clear_tree(self) -> None:
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        self.scan_summary_var.set("Escaneando…")
        self.trim_summary_var.set("")

    def _use_tree_selection(self) -> None:
        from tkinter import messagebox
        sel = sorted(int(iid) for iid in self.tree.selection())
        if not sel:
            messagebox.showinfo("dicomdir-gen",
                                "Selecione as fatias na tabela (Ctrl+clique, Shift+clique).")
            return
        self.trim_remove_var.set(_compact_ranges(sel))

    def _update_trim_summary(self) -> None:
        if not self.scan_cache:
            self.trim_summary_var.set("")
            return
        total = len(self.scan_cache.views)
        spec = self.trim_remove_var.get().strip()
        if not spec:
            self.trim_summary_var.set(f"Manterá {total} de {total} fatias.")
            return
        try:
            remove = parse_index_spec(spec, total)
        except ValueError as exc:
            self.trim_summary_var.set(f"⚠ {exc}")
            return
        kept = total - len(remove)
        self.trim_summary_var.set(
            f"Manterá {kept} de {total} fatias (removendo {len(remove)})."
        )

    def _on_run(self) -> None:
        from tkinter import messagebox
        if self.worker and self.worker.is_alive():
            return
        if not self.scan_cache:
            messagebox.showwarning("dicomdir-gen", "Escaneie a pasta primeiro (Passo 1).")
            return
        if not self.output_var.get():
            messagebox.showerror("dicomdir-gen", "Defina a pasta de saída.")
            return
        self.run_btn.configure(state="disabled")
        self.scan_btn.configure(state="disabled")
        self.progress.start(12)
        self.status_var.set("Gerando DICOMDIR…")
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
            self._ui(lambda: messagebox.showerror(
                "dicomdir-gen", f"Erro inesperado: {exc}"))
        finally:
            self._ui(lambda: (
                self.progress.stop(),
                self.run_btn.configure(state="normal"),
                self.scan_btn.configure(state="normal"),
            ))

    def _pipeline_body(self) -> None:
        from tkinter import messagebox
        assert self.scan_cache is not None
        cache = self.scan_cache

        instances = cache.instances
        classification = cache.classification

        # Se ainda há SC por converter (e havia CT também), já sabemos do scan
        # — aqui só decidimos rewrap automaticamente pela config 'auto'/'never'.
        if classification.kept_sc and self.rewrap_var.get() == "never":
            self._ui(lambda: messagebox.showerror(
                "dicomdir-gen",
                "Há arquivos Secondary Capture mas a conversão está desativada. "
                "Ative 'auto' em Opções avançadas."))
            return

        views = cache.views
        remove_spec = self.trim_remove_var.get().strip()
        if remove_spec:
            try:
                to_remove = parse_index_spec(remove_spec, len(views))
            except ValueError as exc:
                self._ui(lambda: messagebox.showerror(
                    "dicomdir-gen", f"Expressão de trim inválida: {exc}"))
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

        output = Path(self.output_var.get())
        output.mkdir(parents=True, exist_ok=True)

        # Primeira validação
        report = validate_series(instances, strict=self.strict_var.get())
        needs_rewrap = any(
            i.code == "E005" and "1.2.840.10008.5.1.4.1.1.7" in i.message
            for i in report.fatal
        )
        if needs_rewrap and self.rewrap_var.get() == "auto":
            diag = diagnose_rewrap(instances)
            if diag.is_candidate:
                rewrap_dir = output / "CT_rewrapped"
                self._log(f"Reconstruindo série como CT Image Storage em {rewrap_dir}…")
                rewrap_series(instances, rewrap_dir)
                instances = scan_directory(rewrap_dir)
                report = validate_series(instances, strict=self.strict_var.get())

        if report.fatal:
            msg = "\n".join(f"  {i.code}: {i.message}" for i in report.fatal[:8])
            self._log("Validação falhou:\n" + msg)
            self._ui(lambda: (
                messagebox.showerror(
                    "dicomdir-gen",
                    "Validação falhou. Veja o log para detalhes."),
                self.status_var.set("Validação falhou — veja o log."),
            ))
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
        self._ui(lambda: (
            messagebox.showinfo(
                "dicomdir-gen",
                f"DICOMDIR gerado em:\n{dicomdir_path}\n\n"
                f"{len(report.filtered)} fatias empacotadas.\n"
                f"Copie a pasta de saída inteira para a mídia de importação do TPS."),
            self.status_var.set(
                f"✓ DICOMDIR gerado · {len(report.filtered)} fatias · "
                f"{size_kb:.1f} KB em {dicomdir_path.parent.name}/"
            ),
        ))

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
    argparse.ArgumentParser(
        prog="dicomdir-gen-gui", description="GUI do dicomdir-gen."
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
