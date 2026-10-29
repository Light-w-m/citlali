"""Check transparent walking frames and prepare the local five-second preview."""

import argparse
import json
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

from prepare_blender_wave_preview import digest


def panel(path, size=(320, 400)):
    with Image.open(path) as frame:
        canvas = Image.new('RGBA', frame.size, (235, 232, 245, 255))
        canvas.alpha_composite(frame.convert('RGBA'))
        return canvas.convert('RGB').resize(size, Image.Resampling.LANCZOS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--manifest', type=Path)
    args = parser.parse_args()
    output = args.output
    frames = sorted((output/'frames').glob('walk_*.png'))
    if [path.name for path in frames] != [f'walk_{frame:04d}.png' for frame in range(1, 151)]:
        raise ValueError('Expected exactly 150 walking frames')
    minimum_border = 1000
    for path in frames:
        with Image.open(path) as frame:
            if frame.mode != 'RGBA' or frame.size != (768, 960):
                raise ValueError(f'Unexpected format: {path}')
            alpha = frame.getchannel('A')
            box = alpha.getbbox()
            if box is None or alpha.getextrema() != (0, 255):
                raise ValueError(f'Missing character or transparency: {path}')
            border = min(box[0], box[1], 768-box[2], 960-box[3])
            if border < 12:
                raise ValueError(f'Cropped model: {path}: {box}')
            minimum_border = min(minimum_border, border)
    sheet = Image.new('RGB', (1280, 852), (235, 232, 245))
    draw = ImageDraw.Draw(sheet)
    for index, number in enumerate((1, 5, 9, 13, 17, 21, 25, 29)):
        x, y = index%4*320, index//4*426
        sheet.paste(panel(frames[number-1]), (x, y+26))
        draw.text((x+12, y+8), f'Frame {number} / {(number-1)/30:.2f}s', fill=(70, 50, 95))
    sheet.save(output/'Citlali_Walk_ContactSheet.jpg', quality=94)
    sheet = Image.new('RGB', (1280, 1278), (235, 232, 245))
    draw = ImageDraw.Draw(sheet)
    for row, view in enumerate(('front', 'side', 'main')):
        for column, number in enumerate((1, 9, 16, 24)):
            x, y = column*320, row*426
            sheet.paste(panel(output/'qa'/f'{view}_{number:03d}.png'), (x, y+26))
            draw.text((x+12, y+8), f'{view} / frame {number}', fill=(70, 50, 95))
    sheet.save(output/'Citlali_Walk_Multiview.jpg', quality=94)
    panel(frames[8], size=(768, 960)).save(output/'Citlali_Walk_Poster.jpg', quality=95)
    movie = output/'Citlali_Walk_5s.mp4'
    subprocess.run([
        'ffmpeg', '-hide_banner', '-loglevel', 'error', '-y',
        '-f', 'lavfi', '-i', 'color=c=0xebe8f5:s=768x960:r=30',
        '-framerate', '30', '-start_number', '1', '-i', str(output/'frames'/'walk_%04d.png'),
        '-filter_complex', '[0:v][1:v]overlay=shortest=1:format=auto,format=yuv420p[v]',
        '-map', '[v]', '-frames:v', '150', '-an', '-c:v', 'libx264', '-crf', '17',
        '-preset', 'medium', '-movflags', '+faststart', str(movie),
    ], check=True)
    probe = subprocess.run(['ffprobe', '-v', 'error', '-show_streams', '-show_format',
                            '-of', 'json', str(movie)], capture_output=True, text=True, check=True)
    metadata = json.loads(probe.stdout)
    stream = metadata['streams'][0]
    if (int(stream['nb_frames']) != 150 or stream['r_frame_rate'] != '30/1' or
            abs(float(metadata['format']['duration'])-5.0) > 0.001):
        raise ValueError('Video must have 150 frames, 30 FPS and a five-second duration')
    subprocess.run(['ffmpeg', '-v', 'error', '-i', str(movie), '-f', 'null', '-'], check=True)
    report = json.loads((output/'validation.json').read_text(encoding='utf8'))
    feet = [foot for frame in report['frames'] for foot in frame['feet'].values()]
    hands = [hand for frame in report['frames'] for hand in frame['hands'].values()]
    report.update({'rendered_frames_checked': 150, 'minimum_alpha_border_pixels': minimum_border,
                   'video_duration_seconds': float(metadata['format']['duration']), 'video_decoded': True,
                   'maximum_ankle_target_error_m': max(foot['ankle_target_error_m'] for foot in feet),
                   'knee_flexion_degrees': [min(foot['knee_flexion_degrees'] for foot in feet),
                                            max(foot['knee_flexion_degrees'] for foot in feet)],
                   'minimum_palm_inward_dot': min(hand['palm_inward_dot'] for hand in hands),
                   'minimum_thumb_forward_dot': min(hand['thumb_forward_dot'] for hand in hands)})
    report['artifacts'] = [{'name': path.name, 'bytes': path.stat().st_size, 'sha256': digest(path)}
                           for path in (output/'Citlali_Walk_5s.blend', output/'Citlali_Walk_5s_Rig.blend', movie)]
    (output/'validation.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
    if args.manifest:
        compact = {key: value for key, value in report.items() if key not in ('frames', 'camera_bounds')}
        compact['scope'] = 'Independent local Blender walk study; not yet integrated into desktop pet playback.'
        args.manifest.parent.mkdir(exist_ok=True, parents=True)
        args.manifest.write_text(json.dumps(compact, ensure_ascii=False, indent=2)+'\n', encoding='utf8')
    print(json.dumps({key: report[key] for key in ('rendered_frames_checked', 'video_duration_seconds',
                     'minimum_alpha_border_pixels', 'maximum_ankle_target_error_m', 'knee_flexion_degrees',
                     'minimum_palm_inward_dot', 'minimum_thumb_forward_dot', 'clean_export_armatures',
                     'clean_export_controllers', 'artifacts')}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
