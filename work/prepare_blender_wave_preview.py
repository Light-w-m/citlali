"""Validate local Blender wave frames and encode a five-second MP4 preview.

The .blend, original PMX, textures and generated media stay outside Git. A small
checksum manifest can be supplied with --manifest for source-control review.
"""

import argparse
import hashlib
import json
import subprocess
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageStat


def digest(path):
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(chunk)
    return result.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--manifest', type=Path)
    args = parser.parse_args()
    output = args.output
    frames = sorted((output / 'frames').glob('wave_*.png'))
    if [path.name for path in frames] != [f'wave_{frame:04d}.png' for frame in range(1, 151)]:
        raise ValueError('Expected exactly frames 0001 through 0150')
    bounds = []
    for path in frames:
        with Image.open(path) as frame:
            if frame.mode != 'RGBA' or frame.size != (768, 960):
                raise ValueError(f'Unexpected frame format: {path}')
            alpha = frame.getchannel('A')
            box = alpha.getbbox()
            if not box or min(box[0], box[1], 768 - box[2], 960 - box[3]) < 12:
                raise ValueError(f'Cropped or empty frame: {path}: {box}')
            if alpha.getextrema() != (0, 255):
                raise ValueError(f'Missing transparent/opaque pixels: {path}')
            bounds.append(box)
    first = Image.open(frames[0]).convert('RGBA')
    last = Image.open(frames[-1]).convert('RGBA')
    difference = ImageStat.Stat(ImageChops.difference(first, last)).mean
    if max(difference) > 1:
        raise ValueError(f'Unexpected start/end render difference: {difference}')
    background = (235, 232, 245, 255)
    sheet = Image.new('RGB', (960, 1278), background[:3])
    draw = ImageDraw.Draw(sheet)
    for index, number in enumerate((1, 24, 36, 48, 63, 78, 108, 132, 150)):
        with Image.open(frames[number - 1]) as frame:
            panel = Image.new('RGBA', frame.size, background)
            panel.alpha_composite(frame)
            panel = panel.convert('RGB').resize((320, 400), Image.Resampling.LANCZOS)
        x, y = (index % 3) * 320, (index // 3) * 426
        sheet.paste(panel, (x, y + 26))
        draw.text((x + 14, y + 8), f'{(number - 1) / 30:.2f}s / frame {number}', fill=(69, 53, 91))
    sheet.save(output / 'Citlali_Wave_ContactSheet.jpg', quality=94)
    poster = Image.new('RGBA', (768, 960), background)
    with Image.open(frames[47]) as frame:
        poster.alpha_composite(frame)
    poster.convert('RGB').save(output / 'Citlali_Wave_Poster.jpg', quality=95)
    movie = output / 'Citlali_Wave_5s.mp4'
    subprocess.run([
        'ffmpeg', '-hide_banner', '-loglevel', 'error', '-y',
        '-f', 'lavfi', '-i', 'color=c=0xebe8f5:s=768x960:r=30',
        '-framerate', '30', '-start_number', '1', '-i', str(output / 'frames' / 'wave_%04d.png'),
        '-filter_complex', '[0:v][1:v]overlay=shortest=1:format=auto,format=yuv420p[v]',
        '-map', '[v]', '-frames:v', '150', '-an', '-c:v', 'libx264', '-crf', '17',
        '-preset', 'medium', '-movflags', '+faststart', str(movie),
    ], check=True)
    probe = subprocess.run([
        'ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(movie),
    ], capture_output=True, check=True, text=True)
    metadata = json.loads(probe.stdout)
    stream = metadata['streams'][0]
    if (int(stream['nb_frames']) != 150 or stream['r_frame_rate'] != '30/1'
            or abs(float(metadata['format']['duration']) - 5.0) > 0.001):
        raise ValueError(f'Video timing does not match requested duration: {metadata}')
    # Decode the entire result to catch a truncated file or an invalid encoded frame.
    subprocess.run(['ffmpeg', '-v', 'error', '-i', str(movie), '-f', 'null', '-'], check=True)
    report = json.loads((output / 'validation.json').read_text(encoding='utf8'))
    report.update({'rendered_frames_checked': 150, 'minimum_alpha_border_pixels':
                   min(min(box[0], box[1], 768 - box[2], 960 - box[3]) for box in bounds),
                   'start_end_rgba_mean_difference': difference, 'video_decoded': True,
                   'video_duration_seconds': float(metadata['format']['duration'])})
    report['artifacts'] = [{'name': path.name, 'bytes': path.stat().st_size, 'sha256': digest(path)}
                           for path in (output / 'Citlali_Wave_5s.blend',
                                        output / 'Citlali_Wave_5s.vmd', movie)]
    (output / 'validation.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
    if args.manifest:
        compact = {key: value for key, value in report.items() if key != 'camera_bounds'}
        compact['scope'] = 'Standalone local Blender animation study; desktop pet runtime assets are unchanged.'
        args.manifest.parent.mkdir(parents=True, exist_ok=True)
        args.manifest.write_text(json.dumps(compact, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    print(json.dumps({key: report[key] for key in ('rendered_frames_checked',
                     'minimum_alpha_border_pixels', 'start_end_rgba_mean_difference',
                     'video_duration_seconds', 'artifacts')}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
