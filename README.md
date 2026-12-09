<h1 align="center">茜特菈莉桌宠</h1>

<p align="center">在 Windows 桌面陪你读书、喝饮料，也能用 DeepSeek 聊天和识图。</p>

<p align="center">
  <strong><a href="https://github.com/Light-w-m/citlali/releases/latest">下载 Windows 版</a></strong><br>
  Windows x64 · 下载 <code>CitlaliDesktopPet.exe</code> 后双击运行
</p>

<p align="center">
  <img src="docs/images/cover.jpg" alt="茜特菈莉回头的角色插画" width="680">
</p>

## 桌宠互动

角色透明置顶，动作、表情和中文语音可以离线使用。

| 操作 | 效果 |
| --- | --- |
| 拖动角色 / 滚动鼠标滚轮 | 移动 / 缩放 |
| 双击角色 / 快速来回拖动 | 触发表情 / 触发跺脚彩蛋 |
| 右键角色 | 切换动作、自由走动、播放语音或调整音量 |

## 聊天与识图

右键角色 → **和她聊天** → **设置**，填入自己的 DeepSeek API Key，即可聊天和发送图片。当前源码还支持查看已发送图片、Markdown 与 LaTeX 排版，以及拖选复制格式化回复。[聊天与设置说明](docs/DEEPSEEK.md)

## 开发与更新

[打包与发布](docs/PUBLISHING.md) · [更新记录](docs/RELEASE_NOTES.md)

<details>
<summary>从源码运行</summary>

在 Windows x64 上使用 Python 3.12。将与源码版本对应的 `CitlaliDesktopPet-source-assets.zip` 解压到项目根目录，再运行以下命令。

```powershell
python -m pip install -r requirements.txt
python work/prepare_assets.py
python main.py
```

</details>

<sub>角色及录屏素材归原权利人所有。本项目用于个人桌面体验。</sub>
