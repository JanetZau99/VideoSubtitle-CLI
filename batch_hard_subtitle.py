import argparse
import subprocess
import sys
import time
from pathlib import Path

# 原有字幕处理工具
CLI_PATH = Path(
    r"D:\Video\youtube\VideoSubtitle-CLI\video_subtitle_cli.py"
)

# 支持的视频格式
VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".avi", ".webm"}

def get_video_duration(video_path):
    """获取视频时长，单位为秒"""

    command = [
        "ffprobe",
        "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(video_path)
    ]

    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=True
        )

        duration = float(result.stdout.strip())

        return duration if duration > 0 else None

    except (subprocess.CalledProcessError, ValueError):
        return None


def is_valid_video(video_path, source_video, tolerance=1.0):
    """检查输出视频是否基本完整"""

    if not video_path.is_file():
        return False

    if video_path.stat().st_size == 0:
        return False

    source_duration = get_video_duration(source_video)
    output_duration = get_video_duration(video_path)

    if source_duration is None or output_duration is None:
        return False

    return abs(source_duration - output_duration) <= tolerance


def batch_encode(folder):

    folder = Path(folder).expanduser().resolve()

    # 1. 检查路径
    if not folder.is_dir():
        print(f"文件夹不存在:{folder}")
        return 

    if not CLI_PATH.is_file():
        print(f"字幕工具不存在:{CLI_PATH}")
        return 

    # 2. 创建输出文件夹
    output_folder = folder / "硬字幕"
    output_folder.mkdir(exist_ok=True)

    # 3. 获取所有视频文件
    videos = sorted(
        file for file in folder.iterdir()
        if file.is_file()
        and file.suffix.lower() in VIDEO_EXTENSIONS
    )

    # 获取字幕文件，并建立文件名索引
    subtitles = {
        file.stem.casefold(): file 
        for file in folder.iterdir()
        if file.is_file() and file.suffix.lower() == ".ass"
    }

    total = len(videos)
    success = []
    failed = []
    skipped = []

    start_time = time.time()

    print(f"\n输入目录：{folder}")
    print(f"输出目录：{output_folder}")
    print(f"视频数量：{total}")
    print(f"字幕数量：{len(subtitles)}")

    # 4. 遍历视频
    for index, video in enumerate(videos, start = 1):
        print("\n" + "=" *60)
        print(f"[{index}/{total}] {video.name}")
        print("=" * 60)

        # 匹配对应的ASS字幕
        ass_file = subtitles.get(video.stem.casefold())

        if ass_file is None:
            print("未找到对应的 ASS 字幕，跳过。")
            skipped.append((video.name, "缺少字幕"))
            continue

        # 设置输出路径
        output_video = output_folder / f"{video.stem}.mp4"

        # 临时文件，避免失败后留下不完整的正式文件
        temp_video = output_video.with_suffix(".partial.mp4")

        task_start = time.time()

        try:

            # 清理旧版本 Bug 创建的错误文件夹
            if output_video.is_dir():

                if not any(output_video.iterdir()):
                    output_video.rmdir()
                    print("已清理错误创建的输出文件夹。")

                else:
                    raise IsADirectoryError(
                        f"输出路径存在非空文件夹：{output_video}"
                    )

            # 避免重复处理
            if is_valid_video(output_video, video):
                print("输出视频已存在，跳过。")
                skipped.append((video.name, "已存在"))
                continue

            # 检查上次执行遗留的临时文件
            if temp_video.exists():

                if not temp_video.is_file():
                    raise IsADirectoryError(
                        f"临时文件路径被文件夹占用：{temp_video}"
                    )

                print("发现上次执行遗留的临时视频，正在检查完整性...")

                if is_valid_video(temp_video, video):

                    temp_video.replace(output_video)

                    success.append(video.name)

                    print("临时视频检查通过，已恢复为正式视频")
                    print("无需重新编码。")

                    continue

                else:

                    print("临时视频不完整，准备重新编码")

                    temp_video.unlink()

            # 5. 构建执行命令
            command = [
                sys.executable,
                str(CLI_PATH),
                "--encode-hard",
                str(video),
                "--ass-file",
                str(ass_file),
                "--output-video",
                str(temp_video),
                "--review-confirmed"
            ]

            print(f"视频：{video.name}")
            print(f"字幕：{ass_file.name}")
            print("开始合成硬字幕...")

            # 6. 执行硬字幕合成
            subprocess.run(
                command,
                check=True,
                cwd=str(folder)
            )

            if not temp_video.is_file() or temp_video.stat().st_size == 0:
                raise RuntimeError("未生成有效的输出文件")

            temp_video.replace(output_video)

            elapsed = time.time() - task_start

            success.append(video.name)

            print(f"合成成功，耗时{elapsed:.1f} 秒")

        # FFmpeg 或 CLI 执行失败
        except subprocess.CalledProcessError as error:

            failed.append((video.name, str(error)))

            print(f"编码失败：{error}")

            # 删除可能不完整的临时视频
            if temp_video.is_file():
                try:
                    temp_video.unlink()
                except OSError as cleanup_error:
                    print(f"临时文件清理失败：{cleanup_error}")

        # 文件操作或其他运行错误
        except (OSError, RuntimeError) as error:

            failed.append((video.name, str(error)))

            print(f"处理失败：{error}")

            # 保留可能已经编码完成的视频
            if temp_video.is_file():
                print(f"已保留临时视频：{temp_video}")

    # 7. 输出执行报告
    elapsed = time.time() - start_time

    print("\n" + "=" * 60)
    print("批量硬字幕处理完成")
    print("=" * 60)

    print(f"视频总量：{total}")
    print(f"成功数量：{len(success)}")
    print(f"失败数量：{len(failed)}")
    print(f"跳过数量：{len(skipped)}")
    print(f"总耗时：{elapsed / 60:.2f} 分钟")
    print(f"输出目录：{output_folder}")

    if failed:
        print("\n失败列表：")
        for name, reason in failed:
            print(f"  - {name}: {reason}")


    if skipped:
        print("\n跳过列表：")
        for name, reason in skipped:
            print(f"  - {name}: {reason}")

# 主程序
if __name__ == "__main__":

    parser = argparse.ArgumentParser(
        description="批量合成视频与 ASS 硬字幕"
    )

    parser.add_argument(
        "folder",
        nargs="?",
        help="需要处理的视频文件夹"
    )

    args = parser.parse_args()

    folder = args.folder

    if not folder:
        folder = input("请输入视频文件夹路径：").strip().strip('"')

    batch_encode(folder)
