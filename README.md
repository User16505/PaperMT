<p align="center"><img src="webui/static/mark.svg" width="70" alt="PaperMT"></p>

<h1 align="center">PaperMT</h1>

**2GB 显存亮机卡与无独显轻薄本也能跑的全离线论文翻译平台**

PaperMT 基于 [PaddleOCR-VL 1.8](https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.8-GGUF) 和 [Hy-MT3 1.8B](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF) 构建。前者识别论文中的正文、公式和表格，后者将英文译为简体中文。

首次安装需联网下载模型和运行库。装好后，断网也能识别、翻译和导出论文，原文和译文都留在本机。

- **2GB 显存亮机卡**　[下载 Hybrid 版](https://github.com/User16505/PaperMT/releases/download/v1.0.0/PaperMT-Hybrid-Windows-x64.exe) · CPU 负责版面分析和识别，支持 Vulkan 的显卡负责翻译。
- **无独显轻薄本**　[下载 CPU 版](https://github.com/User16505/PaperMT/releases/download/v1.0.0/PaperMT-CPU-Windows-x64.exe) · 识别和翻译都用 CPU，建议配备 16 GB 内存。

实测使用同一页示例论文，Core i7-12700 纯 CPU 和搭配 GeForce GT 1030 2GB 的 Hybrid 模式均完成了整页识别与翻译。轻薄本的实际速度取决于处理器、内存和散热。

导入 PDF 或图片后，可按双栏阅读顺序识别、拼接跨页段落并对照查看原文和译文。修改提示词后可复用识别结果，译文可导出为 PDF、Word、Markdown 或 HTML。

**[下载 Windows x64 安装包](https://github.com/User16505/PaperMT/releases/latest)**　·　[反馈 Bug](https://github.com/User16505/PaperMT/issues/new?template=bug_report.yml)　·　[详细使用说明](webui/使用说明.md)　·　[模型与依赖](THIRD_PARTY.md)　·　[校验值](SHA256SUMS.txt)

## 选哪个版本

四个版本使用相同的翻译模型，功能一致。只需下载一个安装包。显存数字是选型建议，实际占用取决于页面尺寸、并发量、驱动和其他程序。

| 安装程序 | 适合的电脑 | 版面分析 | 文字、公式和表格识别 | 翻译 |
| --- | --- | --- | --- | --- |
| [CPU](https://github.com/User16505/PaperMT/releases/download/v1.0.0/PaperMT-CPU-Windows-x64.exe) | 无独显轻薄本、办公电脑或显卡驱动受限的设备 | CPU | CPU | CPU |
| [Hybrid](https://github.com/User16505/PaperMT/releases/download/v1.0.0/PaperMT-Hybrid-Windows-x64.exe) | 支持 Vulkan 的小显存显卡，例如 GT 1030 2GB | CPU | CPU | Vulkan |
| [Vulkan](https://github.com/User16505/PaperMT/releases/download/v1.0.0/PaperMT-Vulkan-Windows-x64.exe) | 驱动支持 Vulkan 的 AMD、Intel 或 NVIDIA 显卡，建议独立显存 8 GB 起 | CPU | Vulkan | Vulkan |
| [CUDA](https://github.com/User16505/PaperMT/releases/download/v1.0.0/PaperMT-CUDA-Windows-x64.exe) | 适配 CUDA 12.9 的 NVIDIA 显卡和驱动，建议独立显存 12 GB 起 | Paddle GPU | CUDA | CUDA |

- Vulkan 和 CUDA 需要同时容纳识别与翻译模型。遇到显存不足可换用 Hybrid 或 CPU。
- **设备范围** 表中表示主要推理任务在哪个设备上运行。Vulkan 版保留 CPU 版面分析。CUDA 版还会尝试使用 GPU 做跨页后处理，部分算子可能回退到 CPU。所有版本的 PDF 渲染、文件读写、排版和导出都需要 CPU。
- **验证范围** Vulkan 版已验证安装流程和显卡枚举。CUDA 版已验证解包、依赖解析和显卡枚举。两版均未在大显存显卡上完成整页测试，建议先用示例试跑。

## 安装与启动

1. 准备 Windows 10/11 x64，建议至少 16 GB 内存。CPU、Hybrid、Vulkan 建议预留 12 GB，CUDA 建议预留 25 GB。安装最新的显卡驱动，CPU 版无需显卡驱动。PDF 导出需要 Edge 或 Chrome。
2. 从 [Releases](https://github.com/User16505/PaperMT/releases) 下载所选版本的 EXE。请核对发布页提供的 SHA-256。安装包未做商业代码签名，按本机安全策略运行。
3. 双击安装程序，选择目录，点击 **开始安装**。首次安装需联网访问 GitHub、PyPI、Hugging Face 和 Paddle 的模型服务，下载量为数 GB。无需自己安装 Python、下载权重或运行量化命令。下载失败可用同一安装包、同一目录重试。
4. 双击桌面快捷方式或安装目录中的 **PaperMT.cmd**，在浏览器打开 [本机工作台](http://127.0.0.1:8918/)。安装完成后识别和翻译可离线运行，论文由本机处理。
5. 拖入 PDF，选择学科并点 **翻译**。在 **设置 → 运行状态** 查看版本、引擎和模型状态。

## 日常操作

- 通过顶部菜单选择通用学术、电气工程、计算机科学、机械工程、经济与管理或自定义。各预设分别保存提示词、术语和译后纠错规则。
- **仅用已有原文重新翻译** 可重用 OCR 结果。请注意重新翻译会替换相应页面的手动修改。
- 关闭浏览器后后台服务继续运行。若要切换版本，先从 **设置 → 运行状态 → 退出本地服务** 停止当前实例。一次只运行一个版本，工作台和翻译引擎分别占用本机 8918 和 8119 端口。
- 四版默认安装到当前用户 LocalAppData 目录下的 PaperMT 子目录，文档、设置及历史分别保存在各自的 **webui/data**，未加密。换版或卸载前请退出服务并备份此目录。不要直接把旧版引擎路径覆盖到新版本。安装程序不会迁移旧工作台的数据。
- 使用前请核对重要数字、公式及专业术语。

## 问题反馈

遇到问题时，可以先[查看已有反馈](https://github.com/User16505/PaperMT/issues)，也可以直接[提交 Bug 反馈](https://github.com/User16505/PaperMT/issues/new?template=bug_report.yml)。安装日志在安装目录的 `install.log`，运行日志在 `webui/data/logs`。反馈内容公开可见，请只粘贴相关报错，先删去个人信息、论文内容和密钥。

## 下载安装包

请在上方表格点对应版本的名称，或从 [v1.0.0 发布页](https://github.com/User16505/PaperMT/releases/tag/v1.0.0) 的 Assets 选一个 EXE。GitHub 自动生成的 Source code 压缩包仅为发布说明和依赖清单的快照，不包含完整程序。
