# Blender 五秒走路动作

使用本机 `D:\Blender\models\茜特菈莉\茜特拉莉_夏日.pmx` 的原有骨骼制作自然步行。总长 150 帧、30 FPS、5 秒，每秒一个左右脚步态循环，角色向正前方移动 2.75 米，相机同步跟随，预览从前侧方完整拍摄全身，768 × 960。透明帧只包含角色，没有地面、网格、骨骼线、控制线或额外轮廓描边。

## 本地交付

输出目录：`D:\Blender\animations\Citlali_Walk_5s`。

- `Citlali_Walk_5s.mp4`：五秒浅紫背景预览。
- `Citlali_Walk_5s.blend`：**干净模型版**。所有已求值的变形烘焙为 151 个绝对形态键，包含眨眼；文件中没有骨架、控制器、空物体、蒙皮修饰器或动作驱动器。仅模型可见，相机和灯光已隐藏，视图叠加与 gizmo 已关闭。贴图内嵌，单文件即可打开播放，不需要插件或外部缓存。
- `Citlali_Walk_5s_Rig.blend`：可编辑的骨架源工程，骨架和控制器默认隐藏。要调整骨骼，可在 Outliner 中取消骨架隐藏，并打开视图叠加。
- `frames/walk_0001.png` 至 `walk_0150.png`：原生透明 RGBA 帧。
- `Citlali_Walk_ContactSheet.jpg`、`Citlali_Walk_Multiview.jpg`：一轮动作分解及正面、侧面、主视角检查。
- `validation.json`：逐帧取景、膝盖和掌面方向、IK 精度、烘焙误差、循环接缝、透明边界及视频校验记录。

两个工程均可用普通 Blender 打开，按空格播放。渲染范围 1～150 帧；第 151 帧保留下一轮的首帧姿势，用于平滑循环，不重复编码进五秒视频。

## 人体方向与落地处理

角色正前为 −Y，上为 +Z。保留 PMX 原有膝盖 IK 及正向屈伸限制，关闭拉伸；不同时给控制链和 D 变形骨加旋转，防止双重变形。脚掌先接地、支撑、蹬离，再在摆动期抬脚；平脚支撑段的脚相对地面固定。骨盆有轻微升降、左右重心与转动，上身反向补偿，两臂与腿反向摆动，手肘保留轻微自然屈曲。

上次挥手的手部错误来自镜像掌面符号和左手朝向。此动作不在手腕上强行扭转：腕部保持与前臂的自然关系，左掌朝 −X、右掌朝 +X，拇指均朝前。每一帧检查掌面向内、拇指向前、膝盖向前、关节角与脚踝目标精度；另用正、侧视图审查姿势。骨架源工程与纯模型版的顶点在多个关键帧逐点对照。

此次为独立的 Blender 试作，尚未接入桌宠，不更改现有桌宠的播放器、帧包或 EXE。头发和衣摆保留原模型的蒙皮关系，本次没有启用刚体物理。

原模型由 miHoYo 提供、观海改造，其 readme 禁止商用和二次配布。模型、打包工程、逐帧图和视频均只保留在本机；仓库仅提交脚本、说明与 `assets/blender-walk/source.json` 校验表。

## 重新生成

复用本地官方 [MMD Tools v4.5.14](https://github.com/MMD-Blender/blender_mmd_tools/releases/tag/v4.5.14) 源码与其自带依赖，不修改 Blender 全局插件设置。在项目根目录使用 PowerShell：

```powershell
& 'D:\Blender\blender\blender.exe' --background --factory-startup --python-exit-code 1 --python work/create_blender_walk.py -- --model 'D:\Blender\models\茜特菈莉\茜特拉莉_夏日.pmx' --addon-source work/sources/mmd-tools/blender_mmd_tools-4.5.14 --output 'D:\Blender\animations\Citlali_Walk_5s' --render
python work/prepare_blender_walk_preview.py 'D:\Blender\animations\Citlali_Walk_5s' --manifest assets/blender-walk/source.json
```

首次检查姿势时省略 `--render`，生成工程和多视角检查帧后，再从干净模型版运行 Blender 的后台动画渲染。预览准备脚本需要 Pillow、ffmpeg 与 ffprobe。
