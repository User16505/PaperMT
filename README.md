<p align="center"><img src="webui/static/mark.svg" width="70" alt="PaperMT"></p>

<h1 align="center">PaperMT</h1>

<p align="center"><a href="LICENSE">Apache-2.0</a> · <a href="https://github.com/User16505/PaperMT/archive/refs/tags/v1.0.0-Beta.2.zip">下载完整源码</a> · <a href="#从源码构建">从源码构建</a></p>

**2GB 显存亮机卡与无独显轻薄本也能跑的全离线论文翻译平台**

PaperMT 基于 [PaddleOCR-VL 1.8](https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.8-GGUF) 和 [Hy-MT3 1.8B](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF) 构建。前者识别论文中的正文、公式和表格，后者将英文译为简体中文。

首次安装需联网下载模型和运行库。装好后，断网也能识别、翻译和导出论文，原文和译文都留在本机。

**[下载 PaperMT 1.0.0-Beta.2 · Hybrid（Windows x64）](https://github.com/User16505/PaperMT/releases/download/v1.0.0-Beta.2/PaperMT-Hybrid-Windows-x64.exe)**　·　[查看所有版本](https://github.com/User16505/PaperMT/releases/tag/v1.0.0-Beta.2)

**不建议使用纯 CPU 版。** 即使没有独立显卡，也请优先选择 Hybrid。只有核显性能非常弱，或显卡无法使用 Vulkan 时，才建议选择纯 CPU 版。

Hybrid 用 CPU 识别论文，用显卡翻译。GT 1030 2 GB 的实测翻译速度约为 20 tokens/s。搭载 Ryzen 7 7840HS 的战 99 在测试中使用 Hybrid 约为 35 tokens/s，纯 CPU 约为 6 tokens/s。该笔记本使用 Hybrid 识别并翻译一篇 18 页论文约需 15 分钟。耗时随版面、驱动和系统负载变化。

导入 PDF 或图片后，可按双栏阅读顺序识别、拼接跨页段落并对照查看原文和译文。修改提示词后可复用识别结果，译文可导出为 PDF、Word、Markdown 或 HTML。

[反馈 Bug](https://github.com/User16505/PaperMT/issues/new?template=bug_report.yml)　·　[详细使用说明](webui/使用说明.md)　·　[模型与依赖](THIRD_PARTY.md)　·　[校验值](https://github.com/User16505/PaperMT/releases/download/v1.0.0-Beta.2/SHA256SUMS.txt)

## 选哪个版本

四个版本使用相同的翻译模型，功能一致。只需下载一个安装包。显存数字是选型建议，实际占用取决于页面尺寸、并发量、驱动和其他程序。

| 安装程序 | 适合的电脑 | 版面分析 | 文字、公式和表格识别 | 翻译 |
| --- | --- | --- | --- | --- |
| [Hybrid](https://github.com/User16505/PaperMT/releases/download/v1.0.0-Beta.2/PaperMT-Hybrid-Windows-x64.exe) | 优先推荐给支持 Vulkan 的核显轻薄本和小显存显卡，例如 GT 1030 或 7840HS | CPU | CPU | Vulkan |
| [Vulkan](https://github.com/User16505/PaperMT/releases/download/v1.0.0-Beta.2/PaperMT-Vulkan-Windows-x64.exe) | 驱动支持 Vulkan 的 AMD、Intel 或 NVIDIA 显卡，建议独立显存 8 GB 起 | CPU | Vulkan | Vulkan |
| [CUDA](https://github.com/User16505/PaperMT/releases/download/v1.0.0-Beta.2/PaperMT-CUDA-Windows-x64.exe) | 适配 CUDA 12.9 的 NVIDIA 显卡和驱动，建议独立显存 12 GB 起 | Paddle GPU | CUDA | CUDA |
| [CPU](https://github.com/User16505/PaperMT/releases/download/v1.0.0-Beta.2/PaperMT-CPU-Windows-x64.exe) | 仅适合核显非常弱或无法使用 Vulkan 的设备 | CPU | CPU | CPU |

- Vulkan 和 CUDA 需要同时容纳识别与翻译模型。遇到显存不足优先换用 Hybrid。
- **设备范围** 表中表示主要推理任务在哪个设备上运行。Vulkan 版保留 CPU 版面分析。CUDA 版还会尝试使用 GPU 做跨页后处理，部分算子可能回退到 CPU。所有版本的 PDF 渲染、文件读写、排版和导出都需要 CPU。
- **验证范围** Vulkan 版已验证安装流程和显卡枚举。CUDA 版已验证解包、依赖解析和显卡枚举。两版均未在大显存显卡上完成整页测试，建议先用示例试跑。

## 安装与启动

1. 准备 Windows 10/11 x64，建议至少 16 GB 内存。CPU、Hybrid、Vulkan 建议预留 12 GB，CUDA 建议预留 25 GB。安装最新的显卡驱动，CPU 版无需显卡驱动。PDF 导出需要 Edge 或 Chrome。
2. 从 [Releases](https://github.com/User16505/PaperMT/releases) 下载所选版本的 EXE。请核对发布页提供的 SHA-256。安装包未做商业代码签名，按本机安全策略运行。
3. 双击安装程序，选择目录，点击 **开始安装**。首次安装需联网下载数 GB 文件。模型默认优先从 ModelScope（魔搭）下载，失败后切换至 Hugging Face，也可手动指定来源。运行库和后处理文件仍需访问 GitHub、PyPI 和飞桨等服务。下载模型时会同步检查运行环境。首次加载 PaddlePaddle 和 PaddleOCR 可能需要一些时间，可在安装目录的 install.log 查看分项耗时。安装中可以点击 **停止安装**。无需自己安装 Python、下载权重或运行量化命令。下载失败可用同一安装包、同一目录重试。
4. 从开始菜单启动对应版本，或双击桌面快捷方式、安装目录中的 **PaperMT.exe**，在浏览器打开 [本机工作台](http://127.0.0.1:8918/)。安装完成后识别和翻译可离线运行，论文由本机处理。
5. 拖入 PDF，选择学科并点 **翻译**。在 **设置 → 运行状态** 查看版本、引擎和模型状态。

### 从旧版升级

先在 **设置 → 运行状态** 退出本地服务，备份安装目录的 `webui/data` 文件夹。用相同版本的安装包选择原目录，例如 Hybrid 升级到 Hybrid。旧版若安装到自选目录，首次升级请用图形安装器选回该目录。不同版本之间不会自动迁移数据。

### 命令行安装

下载对应版本后，可在安装包所在目录打开 PowerShell 静默安装。请先退出正在运行的 PaperMT。首次安装需要联网，完成后可从开始菜单启动，安装失败可查阅安装目录中的 `install.log`。

```powershell
$process = Start-Process -FilePath ".\PaperMT-Hybrid-Windows-x64.exe" -ArgumentList "--silent" -WindowStyle Hidden -Wait -PassThru
$process.ExitCode
```

返回 0 表示成功，1618 表示有实例或安装任务占用。可在 Windows 的“已安装的应用”中卸载，卸载时保留 `webui/data` 中的论文和设置。

## 日常操作

- 通过顶部菜单选择通用学术、电气工程、计算机科学、机械工程、经济与管理或自定义。各预设分别保存提示词、术语和译后纠错规则。
- 在 Markdown 编辑器右下角查看保存状态。点击 **保存** 或按 **Ctrl+S** 立即保存。**设置 → 常规 → 自动保存修改** 默认开启。
- **仅用已有原文重新翻译** 可重用 OCR 结果。请注意重新翻译会替换相应页面的手动修改。
- 关闭浏览器后后台服务继续运行。若要切换版本，先从 **设置 → 运行状态 → 退出本地服务** 停止当前实例。一次只运行一个版本，工作台和翻译引擎分别占用本机 8918 和 8119 端口。
- 四版默认安装到当前用户 LocalAppData 目录下的 PaperMT 子目录，文档、设置及历史分别保存在各自的 **webui/data**，未加密。换版或卸载前请退出服务并备份此目录。不要直接把旧版引擎路径覆盖到新版本。安装程序不会迁移旧工作台的数据。
- 使用前请核对重要数字、公式及专业术语。

## 问题反馈

遇到问题时，可以先[查看已有反馈](https://github.com/User16505/PaperMT/issues)，也可以直接[提交 Bug 反馈](https://github.com/User16505/PaperMT/issues/new?template=bug_report.yml)。安装日志在安装目录的 `install.log`，运行日志在 `webui/data/logs`。反馈内容公开可见，请只粘贴相关报错，先删去个人信息、论文内容和密钥。

## 下载安装包

请在上方表格点对应版本的名称，或从 [v1.0.0-Beta.2 发布页](https://github.com/User16505/PaperMT/releases/tag/v1.0.0-Beta.2) 的 Assets 选择一个带 Windows-x64 字样的 EXE。

## 开源协议

PaperMT 的工作台、前端和安装器源码采用 [Apache License 2.0](LICENSE)，允许在遵守协议的前提下使用、修改、商用和再分发。版权及归属信息见 [NOTICE](NOTICE)。模型、推理引擎和第三方库遵循各自的许可，详见 [第三方说明](THIRD_PARTY.md)。

## 从源码构建

可以克隆本仓库，也可以下载 GitHub 自动生成的 [源码 ZIP](https://github.com/User16505/PaperMT/archive/refs/tags/v1.0.0-Beta.2.zip) 或 [tar.gz](https://github.com/User16505/PaperMT/archive/refs/tags/v1.0.0-Beta.2.tar.gz)。解压后进入项目根目录即可构建。

在 Windows x64 上安装 Python 3.13 和 .NET Framework 4.8，打开 PowerShell，进入仓库根目录后运行

```powershell
py -3.13 -B -X utf8 setup/build.py
```

构建脚本使用系统的 C# 编译器，首次运行会下载并校验固定版本的 uv。生成的四个安装程序、旧版启动修复工具和校验清单位于 `dist/`。选择一个安装程序运行即可。安装程序会创建独立的 Python 环境并下载所需的引擎和模型。模型权重、用户设置和文档历史均不随源码分发。

### 代码结构

- `webui/` 包含本地服务、识别、翻译、术语处理与导出逻辑。
- `webui/static/` 包含前端和离线渲染依赖。
- `setup/` 包含 Windows 安装器、构建脚本、依赖版本与下载清单。
- `webui/tests/` 包含独立运行的回归测试。

### 运行离线测试

可以用已安装的 Hybrid 版 Python 环境运行源码中的测试。如果自定义了安装目录，请调整第一行的路径。

```powershell
$python = Join-Path $env:LOCALAPPDATA 'PaperMT\Hybrid\.venv\Scripts\python.exe'
& $python -I -B -X utf8 webui/tests/check_translate_client.py
& $python -I -B -X utf8 webui/tests/check_adversarial_numeric.py
```

默认跳过需要实时翻译模型的两项测试。要运行它们，请确认本机已启动对应的翻译服务，再为第一条测试命令添加 `--live`。浏览器脚本测试需要 Node.js，PDF 导出测试需要 Edge 或 Chrome。
