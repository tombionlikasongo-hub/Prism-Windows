# Third-party notices

Prism for Windows is a separate Python / Win32 implementation. Its desktop interaction was inspired by the macOS Prism project based on [Freefall](https://github.com/walidboulanouar/freefall/tree/4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee). See [Freefall MIT notice](LICENSES/Freefall.txt).

## Speech models in the Windows archive

The application uses selected ONNX exports and token files distributed by [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx). The [model manifest](prism/models.py) pins download locations and SHA-256 values. Original files are selected and renamed, with no training or change to their weights. No model weights are committed to the source tree.

| Purpose | Source | License |
| --- | --- | --- |
| Mandarin transcription | [OpenAI Whisper base](https://github.com/openai/whisper), multilingual, int8 ONNX | [MIT](LICENSES/Whisper.txt) |
| Keyword spotting | [Zipformer zh-en 3M, 2025-12-20](https://www.modelscope.cn/models/pkufool/icefall-kws-zipformer-zh-en-3M-2025-12-20) | [Apache 2.0](LICENSES/Apache-2.0.txt) |
| Speaker embeddings | [3D-Speaker CAM++](https://www.modelscope.cn/models/iic/speech_campplus_sv_zh-cn_16k-common) | [Apache 2.0](LICENSES/Apache-2.0.txt) and [model notice](LICENSES/CAM-Plus-Plus.txt) |

Whisper Turbo is an optional post-install download of the [sherpa-onnx int8 export](https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models) of OpenAI Whisper under the [same MIT license](LICENSES/Whisper.txt). It is not included in the portable ZIP.

## Runtime

The release includes [pySerial 3.5](LICENSES/pyserial.txt), CPython, [Tcl](https://github.com/tcltk/tcl/blob/core-8-6-15/license.terms) and [Tk](https://github.com/tcltk/tk/blob/core-8-6-15/license.terms), Python wheels declared in [requirements.txt](requirements.txt), [PortAudio](LICENSES/PortAudio.txt) and [ONNX Runtime](LICENSES/ONNX-Runtime.txt). The build collects interpreter, toolkit and package license files under LICENSES. The executable uses the [PyInstaller bootloader with the distribution exception](https://pyinstaller.org/en/stable/license.html).

Optional cloud integrations use credentials supplied by the person running Prism. No commercial cloud models, individual credentials or personal profile files are redistributed. Local Ollama and the standalone Whisper service are installed separately by the user.
