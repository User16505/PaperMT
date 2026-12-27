# 组件、模型与来源

PaperMT 自有代码按 [Apache-2.0](LICENSE) 发布。本项目的开源许可不改变以下第三方组件的许可。项目归属信息见 [NOTICE](NOTICE)，前端依赖的版本和来源见 [浏览器资源说明](webui/static/vendor/NOTICE.txt)。

安装程序内含工作台、示例 PDF、离线预览所需的浏览器资源和 [uv 0.13.16](https://github.com/astral-sh/uv/releases/tag/0.13.16)（MIT / Apache-2.0）。原始许可保存在 [setup/licenses](setup/licenses) 和 [webui/static/vendor](webui/static/vendor)。浏览器资源包括 markdown-it、DOMPurify 和 MathJax。

WinGet 安装包还包含 [CPython 3.13.9 Windows 嵌入式发行版](https://www.python.org/downloads/release/python-3139/) 及[工作台依赖](setup/workbench.lock)。许可和版权声明随安装保留在 `setup/runtime/LICENSE.txt`、`setup/runtime/packages/` 下各包的许可证目录和 `setup/licenses/` 中，含 [latex2mathml](https://github.com/roniemartinez/latex2mathml/blob/3.81.1/LICENSE) 的 MIT 许可。

模型支持从 ModelScope 或 Hugging Face 下载。两种来源均校验同一份 SHA-256。以下文件由四个标准版按所选版本下载。Workbench 无引擎版仅安装 [工作台依赖](setup/workbench.lock)，推理程序、OCR 环境及模型均由用户自行提供。模型和第三方组件的使用及再分发遵循各自的许可条款。下载地址、固定版本、文件长度和 SHA-256 见 [下载清单](setup/downloads.json)。

| 组件 | 用途 |
| --- | --- |
| [PaddleOCR-VL-1.8-GGUF](https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.8-GGUF) | 从官方权重在本机量化为 Q4_K_M，保留原始视觉投影文件 |
| [PP-DocLayoutV4](https://huggingface.co/PaddlePaddle/PP-DocLayoutV4) | 版面检测及阅读顺序 |
| [PaddleX](https://github.com/PaddlePaddle/PaddleX) | PaddleOCR-VL 1.8 跨页后处理和标题层级 |
| [Hy-MT3-1.8B-GGUF](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF) | 官方 Q4_K_M 翻译权重，8K 上下文 |
| [llama.cpp b13171](https://github.com/ggml-org/llama.cpp/releases/tag/b13171) | CPU、Vulkan、CUDA 的本机推理程序和量化工具 |
| [PaddlePaddle](https://www.paddlepaddle.org.cn/documentation/docs/zh/install/pip/windows-pip.html) | Paddle 3.2.1，CUDA 版使用 cu129 GPU 轮子 |
| [NVIDIA CUDA](https://developer.nvidia.com/cuda-toolkit) | CUDA 版使用上游提供的 llama.cpp CUDA 12.4 运行库及独立的 Paddle CUDA 12.9 环境 |
| [Python](https://www.python.org/) | 通过 uv 安装独立的 CPython 3.13.9 环境 |

[CPU / Hybrid / Vulkan 依赖](setup/cpu.lock) · [CUDA 依赖](setup/cuda.lock)。安装程序不会将论文上传至上述服务。
