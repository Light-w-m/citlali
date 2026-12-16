# 源码运行与打包

## 本地运行

使用 Windows x64 和 Python 3.12。在 [Releases](https://github.com/Light-w-m/citlali/releases) 下载与源码匹配的 `CitlaliDesktopPet-source-assets.zip`，解压到项目根目录，合并到已有的 `assets/`。压缩包包含主动作、拖动、跺脚、走动、动画指针和语音素材。

在项目根目录执行以下命令。

```powershell
python -m pip install -r requirements.txt
python work/prepare_assets.py
python main.py
```

`main.py` 启动 `src/citlali_pet/` 中的桌宠。素材准备脚本会校验文件，并在 `work/repaired-assets/` 生成播放包。

素材包的 `assets/cursors/` 包含 `Citlali_Animated` 原版 17 个 256×256 动画指针，校验表为 `assets/cursors/source.json`。素材准备和打包时会自动生成 80×80 的抗锯齿版本。运行桌宠无需安装 `Install.inf`。

## 检查代码

`work/tests/` 下的单元测试可离线运行。窗口交互测试单独运行，需要 Windows 桌面和已准备好的素材。

```powershell
python -m pip install ruff==0.17.7 numpy
ruff check .
ruff format --check .
python -m unittest discover -s work/tests -t .
python work/test_pink_menu.py
```

## 打包与验证

```powershell
python -m pip install -r requirements-build.txt
python work/prepare_assets.py
python work/validate_compact_pack.py
python work/validate_stream.py
python -m PyInstaller --noconfirm --distpath work/dist --workpath work/pyinstaller-build work/CitlaliDesktopPet.spec
python work/verify_packaged_standing.py
```

生成的独立程序位于 `work/dist/CitlaliDesktopPet.exe`。最后一条命令会启动它，检查不同缩放比例下的待机循环。

## 准备发布

```powershell
python work/prepare_release.py --exe work/dist/CitlaliDesktopPet.exe
python work/check_publish_repo.py
```

确认仓库检查结果为 `ready: true`。素材有变动时，一并提交更新的 `assets/source-checksums.json`。发布脚本只生成本地文件。

推送代码和版本标签后，在 GitHub Releases 选择对应标签，从 `release/` 上传 `CitlaliDesktopPet.exe`、`CitlaliDesktopPet-source-assets.zip` 和 `SHA256SUMS.txt`。版本说明见 [更新记录](RELEASE_NOTES.md)。
