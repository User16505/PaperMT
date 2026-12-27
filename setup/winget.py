"""Generate local WinGet submission folders from final, immutable release binaries."""
from pathlib import Path
import hashlib
import sys

REPO = "https://github.com/User16505/PaperMT"
VERSION = "1.0.0-Beta.2"
TAG = f"v{VERSION}"
SCHEMA = "1.28.0"
EDITIONS = {
    "Hybrid": ("Vulkan-capable integrated or entry-level graphics. CPU OCR and Vulkan translation. Allow 12 GB.",
               "适合支持 Vulkan 的核显或入门显卡。CPU 识别，显卡翻译。请预留 12 GB。"),
    "CPU": ("CPU-only fallback for systems without usable Vulkan graphics. Allow 12 GB.",
            "纯 CPU 备用版，适合核显很弱或无法使用 Vulkan 的电脑。请预留 12 GB。"),
    "Vulkan": ("Vulkan OCR and translation. 8 GB of dedicated video memory recommended. Allow 12 GB of disk space.",
               "Vulkan 加速识别和翻译。建议独立显存 8 GB 起，请预留 12 GB 磁盘空间。"),
    "CUDA": ("NVIDIA graphics compatible with CUDA 12.9. 12 GB of video memory recommended. Allow 25 GB of disk space.",
             "适合兼容 CUDA 12.9 的 NVIDIA 显卡。建议独立显存 12 GB 起，请预留 25 GB 磁盘空间。"),
}


def generate(assets, destination, edition):
    package = f"User16505.PaperMT.{edition}"
    folder = destination / "manifests" / "u" / "User16505" / "PaperMT" / edition / VERSION
    folder.mkdir(parents=True, exist_ok=True)
    filename = f"PaperMT-{edition}-WinGet-x64.exe"
    with (assets / filename).open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest().upper()
    product = f"PaperMT.{edition}"
    name = "PaperMT " + edition
    alias = "papermt" if edition == "Hybrid" else f"papermt-{edition.lower()}"

    def write(suffix, kind, fields):
        schema = f"https://aka.ms/winget-manifest.{kind}.{SCHEMA}.schema.json"
        content = (f"# yaml-language-server: $schema={schema}\n\n"
                   f"PackageIdentifier: {package}\nPackageVersion: {VERSION}\n"
                   f"{fields.strip()}\nManifestType: {kind}\nManifestVersion: {SCHEMA}\n")
        (folder / f"{package}{suffix}.yaml").write_text(content, encoding="utf-8", newline="\n")

    write("", "version", "DefaultLocale: en-US")
    write(".installer", "installer", f"""
InstallerType: exe
Scope: user
InstallModes:
- interactive
- silent
- silentWithProgress
InstallerSwitches:
  Silent: --silent
  SilentWithProgress: --silent-with-progress
UpgradeBehavior: install
Installers:
- Architecture: x64
  InstallerUrl: {REPO}/releases/download/{TAG}/{filename}
  InstallerSha256: {digest}
  ProductCode: {product}
  AppsAndFeaturesEntries:
  - DisplayName: {name}
    Publisher: User16505
    ProductCode: {product}
""")
    write(".locale.en-US", "defaultLocale", f"""
PackageLocale: en-US
Moniker: {alias}
Publisher: User16505
PublisherUrl: https://github.com/User16505
PublisherSupportUrl: {REPO}/issues
PackageName: {name}
PackageUrl: {REPO}
License: Apache-2.0
LicenseUrl: {REPO}/blob/{TAG}/LICENSE
ShortDescription: Offline OCR and English-to-Chinese translation of research papers on Windows.
Description: >-
  {EDITIONS[edition][0]}
  The installer includes the workbench and its runtime.
  First launch offers a separate download of several GB of engines and models.
  OCR, translation and export run locally after setup.
Tags:
- ocr
- offline
- pdf
- translation
ReleaseNotesUrl: {REPO}/releases/tag/{TAG}
""")
    write(".locale.zh-CN", "locale", f"""
PackageLocale: zh-CN
Publisher: User16505
PackageName: {name}
License: Apache-2.0
ShortDescription: 本地离线论文识别与英译中工作台。
Description: >-
  {EDITIONS[edition][1]}
  安装包自带工作台和文档运行环境。首次启动时可联网下载数 GB 引擎及模型，配置后可离线识别、翻译和导出。
""")
    print(package, digest[:12])


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    output = Path(sys.argv[1]) if len(sys.argv) == 2 else root / "dist" / "winget"
    for key in EDITIONS:
        generate(root / "dist", output, key)
