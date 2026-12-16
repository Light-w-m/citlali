# 源码运行与打包

## 本地运行

使用 Windows x64 和 Python 3.12。在 [Releases](https://github.com/Light-w-m/citlali/releases) 下载与源码匹配的 `CitlaliDesktopPet-source-assets.zip`，解压到项目根目录，合并到已有的 `assets/`。压缩包包含主动作、拖动、跺脚、走动、动画指针和语音素材。

从源码准备素材和打包时，需要能运行 x64 MSVC 的 `cl` 或 MinGW-w64 的 `gcc`，用于编译指针恢复程序。直接使用发布的 `Citlali.exe` 无需安装编译器。请在项目根目录执行以下命令。

```powershell
python -m pip install -r requirements.txt
python work/prepare_assets.py
python main.py
```

`main.py` 启动 `src/citlali_pet/` 中的桌宠。素材准备脚本会校验文件，并在 `work/repaired-assets/` 生成播放包。

首次构建会用 Pillow 把动作编码为短 AVIF 序列，可能需要几分钟。待机和每个动作的首尾帧使用无损 WebP，其余帧按原分辨率保留全彩采样和无损透明通道。后续构建会复用校验通过的播放包。原始动画保留在素材包里。

独立程序内置原始 OGG 语音，只在播放时解码选中的一条。旧素材包中的 PCM WAV 仍可使用。

素材包的 `assets/cursors/` 包含 `Citlali_Animated` 原版 17 个 256×256 动画指针，校验表为 `assets/cursors/source.json`。素材准备和打包时会自动生成 80×80 的抗锯齿版本。运行桌宠无需安装 `Install.inf`。

`CitlaliCursorGuard.exe` 内置于单文件程序，负责在桌宠异常结束时恢复 Windows 保存的指针方案。恢复程序无法启动时，桌宠会保留当前指针。如果同时强制结束桌宠与恢复程序，可在 Windows 鼠标属性的「指针」页重新应用原方案。

## 检查代码

`work/tests/` 下的单元测试可离线运行。窗口交互测试单独运行，需要 Windows 桌面和已准备好的素材。

```powershell
python -m pip install ruff==0.17.7 numpy
ruff check .
ruff format --check .
python -m unittest discover -s work/tests -t .
python work/test_click_through.py
python work/test_pink_menu.py
```

## 打包与验证

```powershell
python -m pip install -r requirements-build.txt
python work/prepare_assets.py
python work/validate_compact_pack.py
python work/validate_stream.py
python -m PyInstaller --noconfirm --distpath work/dist --workpath work/pyinstaller-build work/CitlaliDesktopPet.spec
python work/verify_packaged_voices.py
python work/verify_packaged_expressions.py
python work/verify_packaged_standing.py
```

生成的独立程序位于 `work/dist/Citlali.exe`。最后一条命令会启动它，检查不同缩放比例下的待机循环。

## 准备发布

```powershell
python work/prepare_release.py --exe work/dist/Citlali.exe
python work/check_publish_repo.py
```

确认仓库检查结果为 `ready: true`。素材有变动时，一并提交更新的 `assets/source-checksums.json`。发布脚本只生成本地文件。

推送代码和版本标签后，在 GitHub Releases 选择对应标签，从 `release/` 上传 `Citlali.exe`、`CitlaliDesktopPet-source-assets.zip` 和 `SHA256SUMS.txt`。版本说明见 [更新记录](RELEASE_NOTES.md)。
