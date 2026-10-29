# Blender 招手试作

使用本机 `D:\Blender\models\茜特菈莉\茜特拉莉_夏日.pmx` 的原有骨骼制作右手招手。动作包含自然站姿、抬手、左右挥手、放手回到站姿，150 帧、30 FPS、5 秒，正面全身取景，768 × 960。保留面部形态键并加入轻微嘴角上扬和眨眼。此次为独立的 Blender 动画试作，尚未接入桌宠。

本地输出位于 `D:\Blender\animations\Citlali_Wave_5s`：

- `Citlali_Wave_5s.blend`：可继续编辑的工程，11 张源贴图已打包；相机、灯光和骨骼关键帧均保留。使用 Blender 打开后，按空格播放，数字小键盘 0 查看相机。普通打开、播放和渲染无需另装 MMD Tools。
- `Citlali_Wave_5s.mp4`：浅紫背景的视频预览。
- `Citlali_Wave_5s.vmd`：导出的骨骼动作，方便继续在 MMD 工具中使用。表情以 Blender 工程为准。
- `frames/wave_0001.png` 至 `wave_0150.png`：原生透明 RGBA 帧。
- `Citlali_Wave_ContactSheet.jpg`、`Citlali_Wave_Poster.jpg`：动作检查与封面。
- `validation.json`：逐帧取景、首尾姿势、连续性、透明边缘、视频时长及输出校验记录。

主模型含 439 根骨骼，肩、肘、手腕和手指齐全。此次只做基本骨骼动画，头发和衣裙未启用刚体物理。`茜特菈琳.pmx` 为独立小伙伴，其余 PMX 是道具，本次招手无需导入。

原模型 readme 标明 miHoYo 提供、观海改造，禁止商用和二次配布。模型、贴图、打包工程、视频和逐帧输出均只保留在本机，不放入仓库或 Release；仓库仅记录生成脚本、说明与 `assets/blender-wave/source.json` 校验表。

## 重新生成

导入使用官方 [MMD Tools v4.5.14](https://github.com/MMD-Blender/blender_mmd_tools/releases/tag/v4.5.14)，支持当前 Blender 4.5。将官方源码压缩包解压到 `work/sources/mmd-tools`。脚本在当前后台进程中注册插件并展开它自带的 OpenCC wheel，不改变 Blender 的全局插件设置。

在项目根目录使用 PowerShell：

```powershell
& 'D:\Blender\blender\blender.exe' --background --factory-startup --python-exit-code 1 --python 'work/create_blender_wave.py' -- --model 'D:\Blender\models\茜特菈莉\茜特拉莉_夏日.pmx' --addon-source 'work/sources/mmd-tools/blender_mmd_tools-4.5.14' --output 'D:\Blender\animations\Citlali_Wave_5s' --render
python work/prepare_blender_wave_preview.py 'D:\Blender\animations\Citlali_Wave_5s' --manifest assets/blender-wave/source.json
```

预览准备脚本需要 Pillow、ffmpeg 和 ffprobe。生成阶段检查全部 150 帧的取景、所有骨骼相邻帧角度变化及首尾姿态；预览阶段检查透明通道、画面边界、首尾图像、视频帧数和时长，并完整解码视频。
