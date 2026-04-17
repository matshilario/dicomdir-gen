# dicomdir-gen

CLI em Python para gerar um arquivo `DICOMDIR` padrão PS3.10 a partir de um diretório com uma série CT DICOM solta, pronta para importação em TPS de radioterapia (testado contra Monaco/Elekta 3.30).

## Instalação

```bash
cd dicomdir_gen
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

Para a interface gráfica (Ubuntu/Debian):

```bash
sudo apt install python3-tk    # somente se for usar a GUI
```

## Interface gráfica

```bash
dicomdir-gen-gui
```

Fluxo: escolher pasta de entrada → "Escanear pasta" → a tabela mostra as
fatias (índice, arquivo, InstanceNumber, Z em mm, descrição da série) →
preencher "Índices a remover" (ex.: `1-10,55-65`) ou selecionar linhas na
tabela e clicar "Usar seleção" → "Gerar DICOMDIR". O log em tempo real
mostra cada etapa (scan, rewrap se for Onis SC, validação, escrita).

## Uso rápido

```bash
dicomdir-gen --input /caminho/CT --output /caminho/CT_out --fileset-id CT_PAC01
```

Saída:

```
out/
├── DICOMDIR
└── DICOM/ST000000/SE000000/IM00001 ... IMNNNNN
```

## Opções principais

| Flag | Descrição |
|------|-----------|
| `--input` | Diretório com os arquivos DICOM (obrigatório). |
| `--output` | Destino (default `<input>_dicomdir`). |
| `--fileset-id` | Nome do File-set, até 16 chars A-Z0-9_. |
| `--strict` / `--lenient` | Severidade das regras do validador. |
| `--overwrite {fail,backup,replace}` | Política para DICOMDIR preexistente. |
| `--rewrap {ask,auto,never}` | Converter Secondary Capture (Onis free) em CT Image Storage. |
| `--list-slices` | Lista fatias ordenadas por Z e sai (útil para planejar o trim). |
| `--trim` | Abre prompt interativo para selecionar fatias a remover. |
| `--trim-remove SPEC` | Remove fatias por índice, ex.: `"1-10,55-65"` (não-interativo). |
| `--trim-keep SPEC` | Mantém apenas estas fatias, ex.: `"11-54"`. |
| `--dry-run` | Só escaneia e valida. |

## Exemplos de uso

Geração direta (série já em CT Image Storage):

```bash
dicomdir-gen --input /caminho/CT --output /caminho/CT_out --fileset-id CT_PAC01
```

Rewrap automático de série exportada pelo Onis free:

```bash
dicomdir-gen --input /caminho/CT --output /caminho/CT_out --rewrap auto
```

Listar fatias para planejar o corte:

```bash
dicomdir-gen --input /caminho/CT --list-slices
```

Cortar 10 fatias de cada extremidade (não-interativo) + rewrap + DICOMDIR:

```bash
dicomdir-gen --input /caminho/CT --output /caminho/CT_out --rewrap auto \
             --trim-remove "1-10,55-65"
```

Seleção interativa:

```bash
dicomdir-gen --input /caminho/CT --output /caminho/CT_out --rewrap auto --trim
# mostra tabela de fatias; você digita ex. "1-8,60-65" para remover
```

## Regras do validador

Codificadas a partir do Apêndice 1 do Focal/Monaco Conformance Statement
(`Import Processing for DICOM CT, MR.txt`) e das regras PS3.10/PS3.3:

- **E022** IOP deve ser axial `(1,0,0,0,1,0)` (Monaco rejeita não-axial).
- **E023** Tags mandatórias presentes (PatientName, PatientID, StudyID,
  BitsAllocated/Stored, PixelRepresentation, RescaleSlope/Intercept,
  ImageType).
- **E002–E006** Unicidade de paciente/estudo/série/FrameOfReference.
- **E007–E009** Rows, Columns, PixelSpacing, IOP uniformes entre fatias.
- **E011** Sem IPP duplicado.
- **E012–E013** IPP monotônico e espaçamento uniforme.
- **W014** Localizer removido automaticamente.

## Códigos de saída

| Code | Significado |
|------|-------------|
| 0 | Sucesso. |
| 1 | Erro inesperado de I/O. |
| 2 | Validação fatal. |
| 3 | DICOMDIR já existe e `--overwrite fail`. |

## Roadmap v2

- GUI Tkinter.
- Suporte a MR/RT Structure Set/RT Plan/RT Dose.
- Modo `--network`: envio via C-STORE ao FOCAL_SCP do Monaco (sem DICOMDIR).
- Empacotamento Windows standalone (PyInstaller).

## Testes

```bash
pytest
```
