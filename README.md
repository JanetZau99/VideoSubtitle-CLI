# Video Subtitle CLI · v0.0.1

一个面向本地视频和 YouTube 视频的 AI 字幕命令行工具。

当前版本：`0.0.1`，首个公开版本。

它将视频下载、源字幕读取、AI 翻译、字幕样式生成和 QA 审核整合到一个 CLI 中，适合访谈、公开演讲、纪录片等视频的字幕制作流程。

> 当前版本主要面向 Windows，同时尽量使用跨平台的 Python 标准库实现。项目仍处于早期版本，建议正式发布前先用短视频测试完整流程。

## 功能

- 支持本地视频文件和 YouTube URL
- 支持已有 SRT 字幕，也支持通过 yt-dlp 下载字幕
- 支持源语言、目标语言、双语字幕三种模式
- 支持 OpenAI、Claude、DeepSeek、Ollama 和其他 OpenAI 兼容接口
- 支持翻译缓存和断点续传
- 缓存指纹包含输入、Prompt、Provider、模型、温度、分段规则、术语表和人工校对版本
- 支持按语义和时长重新组合过碎的 ASR 字幕
- 自动生成 QA 报告、`review_required.csv` 和 `manifest.json`
- 生成中英字幕后自动复读 SRT、ASS，并用 bilingual-subtitle V1.1 检查时间轴、配对、阅读速度、数字、语义风险和 ASS 样式
- 支持只读检查已有 ASS / SRT、批量检查目录及原有双语 SRT 审核流程
- 支持默认字幕样式或自定义 ASS 样式
- 按同一份 TXT 批量剪视频和已有 ASS / SRT 字幕，也可只补剪字幕
- 支持外部翻译提示词文件，用户可自定义术语、语气和翻译规则
- 普通流程只生成 SRT、ASS 和审核材料，不自动合成视频
- 人工审核后可通过独立接口合成硬字幕
- 不把 API Key 写入源码或翻译缓存

## 项目结构

当前代码采用 `src` 包结构：

```text
src/video_subtitle/       可复用的流水线代码
config/presets/           样式预设
glossary/                 术语表模板
prompts/                  Prompt 模板
tests/                    自动化测试
work/<project_slug>/      单个项目的输入、中间文件、审核和输出
```

根目录的 `video_subtitle_cli.py` 是启动入口。

具体视频、字幕、缓存和生成视频放在 `work/<project_slug>/`。默认目录名会包含视频名、语言方向和字幕模式，例如 `video__en-zh-CN__bilingual`；同一个视频翻译成不同语言时会自动进入不同目录。需要人为区分同源任务时，可使用 `--project-name`。

## 工作流程

~~~text
视频文件 / YouTube URL
          ↓
       yt-dlp
          ↓
      源语言 SRT
          ↓
   分段、批量翻译、缓存
          ↓
     SRT / ASS 字幕
          ↓
  ASS 字幕与人工审核
~~~

## 运行环境

- Python 3.9 或更高版本
- FFmpeg 和 FFprobe：剪视频时需要，合成硬字幕也需要 FFmpeg。单独剪字幕只需 Python
- yt-dlp：输入 YouTube URL 时需要
- 一个可用的 AI API Key：生成目标语言或双语字幕时需要

## 安装

### 直接运行

~~~powershell
python .\video_subtitle_cli.py --help
~~~

Windows 用户也可以使用：

~~~powershell
.\video-subtitle.cmd --help
~~~

项目本身不依赖第三方 Python 包；yt-dlp 和 FFmpeg 是外部命令行工具。

## 字幕质量检查 V1.1

### 只检查现有字幕

从项目根目录运行。`--validate` 也可写成 `--qa`。只需 Python，无需视频、翻译密钥、FFmpeg 或本机 Skill 目录。

```powershell
# 先用仓库内的英文样例试跑，只看摘要，不写报告
.\video-subtitle.cmd --validate ".\tests\fixtures\sample.srt" --dry-run

# 预期双语时明确指定 bilingual，整轨缺失也会报告
python .\video_subtitle_cli.py --validate ".\video.ass" --mode bilingual --output-dir ".\reports"
$LASTEXITCODE

# 递归检查，保留目录结构，遇到损坏文件仍继续
python .\video_subtitle_cli.py --validate ".\片段" --batch --format json --output-dir ".\reports" --strict
```

- 默认在字幕旁生成 `{name}_qa.csv` 和 `{name}_qa.json`。同目录存在同名 ASS、SRT 时保留扩展名防止相互覆盖。`--format` 可选 `all`、`csv`、`json`。`--dry-run` 只在控制台打印结果。检查已有字幕不会重建项目 manifest。
- `--mode auto` 根据实际内容推断，单语输入不假设整轨缺失。可选 `bilingual`、`source`、`target`。单语模式跳过双语配对和语义对照。ASS 支持两条独立 Dialogue，也支持本项目使用的单条 Dialogue 行内样式。
- 独立检查退出码 0 表示无 ERROR，1 表示有 ERROR 或严格模式下有 WARNING，2 表示参数、配置、文件或执行失败。批量取最严重的退出码。
- JSON 的 `summary` 为总数，`statistics.rule_hits` 按规则统计，`issues` 包含行号和建议，`skipped_checks` 列出未执行项。覆盖时长只计算有效字幕区间的并集。词表和数字比较提供复核线索，仍需核对原声、翻译与实际渲染。

### 生成字幕时自动检查

常规生成命令无需新增参数。英文源轨、中文目标轨和英译中双语输出会自动检查两份落盘字幕。其他语言组合继续使用原审核流程，manifest 标明 V1.1 跳过原因。生成时使用原有 `--subtitle-mode`。`--mode` 和 `--batch` 只适用于独立质检。

- 原 QA 继续负责处理前后字幕映射、术语和人工队列。新报告分别检查生成的 SRT 和 ASS，定位序号以各自文件为准。两个报告可能包含同一问题，请勿将其简单相加。`manifest.json` 的 `artifacts` 存储相对路径，`config.subtitle_qa` 记录各格式结果。
- 默认仍在生成审核材料后暂停，质检发现的问题不改变生成流程的成功退出码。添加 `--strict` 后，V1.1 有 ERROR 或 WARNING 会在写完报告和 manifest 后返回 1。不会自动改字幕或启动压制。
- `--validate-srt` 保留原有严格双行 SRT 审核、审核队列和 manifest 行为。仅想检查文件或需要处理 ASS、多行 SRT 时请用 `--validate`。

### 调整 V1.1 规则

[默认配置](src/video_subtitle/qa/qa-config.json) 随包安装。命令行参数优先于 `--qa-config` 指定的 JSON，其次才是默认值。项目配置只需写变动项。修改 V1.1 阈值不影响原审核规则、翻译缓存和 ASS 输出样式。`--style-file` 控制生成样式，`expected_ass_styles` 控制核对基准。

```powershell
'{"pairing_tolerance_ms":30,"chinese_cps_warning":9}' | Set-Content -Encoding UTF8 ".\my-qa.json"
python .\video_subtitle_cli.py --validate ".\video.ass" --qa-config ".\my-qa.json" --min-duration-ms 1200
```

作为模块使用时，在已安装本项目的 Python 环境运行。`validate_file` 只返回数据，不写报告。

```python
from video_subtitle.qa import validate_file

report = validate_file("video.ass", mode="bilingual", pairing_tolerance_ms=30)
print(report.error_count, report.warning_count)
```

## 按 TXT 剪视频和双语字幕

沿用视频切片的 `clips.txt`，使用 UTF-8 编码。每行一个时间段，可写秒数、`分:秒` 或 `时:分:秒`，小数最多三位。标题可省略，空行和以 `#` 开头的行会被跳过。

~~~text
# 开始时间-结束时间 | 标题
00:04:23.750-00:08:48.600 | 食物也在向身体传递信息
29:02.400-32:09.640 | 为什么西兰花要切碎了吃？
60-90
~~~

**视频已经剪好，只补字幕**。传入与完整视频时间轴一致的双语 ASS 或 SRT。输出沿用原格式，不重新翻译，也不读取视频。

~~~powershell
$dir = "D:\Video\youtube\LuciaAronica"
python .\video_subtitle_cli.py --clip-subs "$dir\bilingual.ass" --clips-file "$dir\clips.txt" --output-dir "$dir\片段"
~~~

**同时剪视频和字幕**。给原来的 `--clip` 命令加上 `--clip-subs` 即可。只用 `--clip` 仍然只剪视频。

~~~powershell
python .\video_subtitle_cli.py --clip "$dir\完整视频.mp4" --clip-subs "$dir\bilingual.ass"
~~~

- 默认在完整视频所在目录查找 `clips.txt`，输出到该目录下的 `片段`。单独剪字幕时，以完整字幕所在目录为准。路径不同时可显式指定 `--clips-file` 和 `--output-dir`。
- 文件名使用 TXT 的顺序和标题，如 `01 食物也在向身体传递信息.mp4` 和 `01 食物也在向身体传递信息.ass`，方便 `batch_hard_subtitle.py` 配对。补剪时请保持原 TXT 的顺序、标题和时间段一致。
- 时间轴以片段起点为零，保留开头的静音。跨越切点的字幕保留完整文字，只截短显示时间。ASS 保留样式和行内标签，时间精度为 0.01 秒。SRT 保留双语换行，重新从 1 编号。
- 加 `--dry-run` 预览文件名和字幕条数，不写入文件。没有字幕的时间段会提示并跳过，不会清除旧文件。
- 默认跳过已有字幕。需要更新时，在**单独剪字幕**的命令后加 `--overwrite`。与 `--clip` 一起使用时，`--overwrite` 也会重新编码视频。

## 审核与追溯

术语表可使用项目内的 `glossary/terminology.example.csv`，通过 `--glossary` 传入。程序默认把每次运行放进 `work/<project_slug>/`，生成文件按用途分层保存：

```text
work/<project_slug>/
├── source/                         # URL 下载的视频和源字幕；本地输入不重复复制
├── intermediate/
│   ├── bilingual.srt               # 中间字幕文件，可用于独立 QA
│   └── translation_cache.json      # 可断点续传的翻译缓存
├── review/
│   ├── qa.json                     # 原流程 QA 结果及 V1.1 摘要
│   ├── subtitle_qa/                # 英文源轨、中文目标轨或英译中的文件质检
│   │   ├── bilingual.ass_qa.json
│   │   ├── bilingual.ass_qa.csv
│   │   ├── bilingual.srt_qa.json
│   │   └── bilingual.srt_qa.csv
│   └── review_required.csv         # 人工审核队列
├── output/
│   ├── bilingual.ass               # 人工审核用 ASS；也是后续硬字幕的输入
│   └── hard_subtitle.mp4           # 硬字幕接口的默认输出（审核后才生成）
├── logs/                           # 预留的运行日志目录
└── manifest.json                   # 项目级追溯记录
```

本地视频和 SRT 可以继续放在项目根目录；它们属于输入，不会被程序移动。也可以使用 `--work-dir` 指定自定义工作区。

manifest 记录每条字幕的原始 cue 映射、重分段信息、翻译配置及人工审核状态，文件中的产物路径使用工作区内的相对路径。

需要重建原有双行 SRT 审核材料时可运行以下命令。

```powershell
python .\video_subtitle_cli.py --validate-srt .\work\video__en-zh-CN__bilingual\intermediate\bilingual.srt
```

## 快速开始

### 交互模式

~~~powershell
python .\video_subtitle_cli.py
~~~

### 本地视频生成双语 ASS

假设本地视频为video.mp4，字幕文件为english.srt。

先设置 API Key。下面以 DeepSeek 为例：

~~~powershell
$env:DEEPSEEK_API_KEY = Read-Host "请输入 DeepSeek API Key" -MaskInput
~~~

然后执行：

~~~powershell
python .\video_subtitle_cli.py .\video.mp4 --srt .\english.srt --source-lang en --target-lang zh-CN --subtitle-mode bilingual --provider deepseek
~~~

最后会生成 `work/video__en-zh-CN__bilingual/output/bilingual.ass`。

### 从 YouTube URL 下载并生成 ASS

~~~powershell
$env:DEEPSEEK_API_KEY = Read-Host "请输入 DeepSeek API Key" -MaskInput
python .\video_subtitle_cli.py "https://www.youtube.com/watch?v=VIDEO_ID" --source-lang en --target-lang zh-CN --subtitle-mode bilingual --provider deepseek
~~~

需要允许使用 YouTube 自动字幕时，增加 --auto-subs。

## AI 平台配置

### OpenAI

~~~powershell
$env:OPENAI_API_KEY = Read-Host "请输入 OpenAI API Key" -MaskInput
python .\video_subtitle_cli.py .\video.mp4 --srt .\english.srt --provider openai --model gpt-4.1-mini
~~~

### Claude

~~~powershell
$env:ANTHROPIC_API_KEY = Read-Host "请输入 Anthropic API Key" -MaskInput
python .\video_subtitle_cli.py .\video.mp4 --srt .\english.srt --provider claude --model claude-sonnet-4-5-20250929
~~~

### DeepSeek

~~~powershell
$env:DEEPSEEK_API_KEY = Read-Host "请输入 DeepSeek API Key" -MaskInput
python .\video_subtitle_cli.py .\video.mp4 --srt .\english.srt --provider deepseek
~~~

### OpenAI 兼容接口

~~~powershell
$env:OPENAI_API_KEY = Read-Host "请输入 API Key" -MaskInput
python .\video_subtitle_cli.py .\video.mp4 --srt .\english.srt --provider compatible --base-url https://your-endpoint.example/v1 --model your-model
~~~

默认环境变量：

| 平台 | 默认环境变量 |
| --- | --- |
| OpenAI | OPENAI_API_KEY |
| Claude | ANTHROPIC_API_KEY |
| DeepSeek | DEEPSEEK_API_KEY |
| OpenAI 兼容接口 | OPENAI_API_KEY |

也可以通过 --api-key-env 指定其他环境变量名。

## 自定义翻译提示词

默认提示词内置在程序中，但不会限制用户修改翻译规则。可以复制 `prompts/translation_prompt.example.txt`，按项目需要修改后使用：

~~~powershell
python .\video_subtitle_cli.py .\video.mp4 --srt .\english.srt --provider deepseek --prompt-file .\my-prompt.txt
~~~

提示词文件支持两个模板变量：

- {{source_lang}}：运行时替换为源语言代码
- {{target_lang}}：运行时替换为目标语言代码

提示词最后必须要求模型返回以下 JSON 结构，否则程序无法可靠解析翻译结果：

~~~json
{"translations": ["第一条译文", "第二条译文"]}
~~~

提示词内容会进入翻译缓存指纹。修改提示词后，程序会自动识别为新配置，不会误用旧提示词生成的缓存。

## 字幕内容模式

通过 --subtitle-mode 选择：

| 参数 | 说明 |
| --- | --- |
| source | 只输出源语言，不调用翻译 API |
| target | 只输出目标语言 |
| bilingual | 源语言和目标语言各一行 |

## 人工审核后合成硬字幕

人工检查 `review/qa.json`、`review/review_required.csv`、适用时的 `review/subtitle_qa/` 和 `output/bilingual.ass` 后，可执行以下命令。

~~~powershell
$projectDir = ".\work\video__en-zh-CN__bilingual"
python .\video_subtitle_cli.py --encode-hard .\video.mp4 `
  --ass-file "$projectDir\output\bilingual.ass" `
  --output-video "$projectDir\output\hard_subtitle.mp4" `
  --review-confirmed
~~~

缺少 `--review-confirmed` 时程序会拒绝合成。需要短预览时，可以增加 `--preview-start` 和 `--preview-duration`。

## 自定义字幕样式

默认样式为：

- 源语言：白色、Arial、字号 56

- 目标语言：浅黄色、Microsoft YaHei、字号 54

- 黑色描边，底部居中

  ![默认样式](./config/Default.png)

### 交互修改

~~~powershell
python .\video_subtitle_cli.py .\video.mp4 --srt .\english.srt --interactive --style-file .\my-style.json --provider deepseek
~~~

### 使用 JSON 样式文件

复制 `config/presets/mobile_1080p.json` 并修改：

~~~powershell
python .\video_subtitle_cli.py .\video.mp4 --srt .\english.srt --style-file .\my-style.json --provider deepseek
~~~

颜色使用 #RRGGBB 格式。ASS 对齐方式使用九宫格：

~~~text
7 8 9   顶部
4 5 6   中部
1 2 3   底部
~~~

## 缓存和断点续传

翻译缓存会保存到项目工作区的 `intermediate/`，统一命名为：

~~~text
work/video__en-zh-CN__bilingual/intermediate/translation_cache.json
~~~

重新执行相同命令时，已完成的字幕段会直接复用，不会重复调用 API。

如果需要完全重新翻译：

~~~powershell
python .\video_subtitle_cli.py .\video.mp4 --srt .\english.srt --start-over --provider deepseek
~~~

如果原始 ASR 字幕切分过碎，可以使用 --resegment。

## 只检查输入配置

对于本地视频，--dry-run 会检查视频和 SRT，并显示分段信息，不会调用 API 或运行 FFmpeg。使用 YouTube URL 时，程序仍需调用 yt-dlp 获取源字幕，可能产生下载行为：

~~~powershell
python .\video_subtitle_cli.py .\video.mp4 --srt .\english.srt --dry-run
~~~

## 项目结构

~~~text
video-subtitle/
├── video_subtitle_cli.py       # 兼容启动入口
├── video-subtitle.cmd
├── pyproject.toml
├── README.md
├── LICENSE
├── src/video_subtitle/         # 正式源代码
├── config/presets/             # 样式预设
├── glossary/                   # 术语表模板
├── prompts/                    # Prompt 模板
├── tests/                      # 自动化测试
└── work/                       # 本地项目工作区
~~~

## 注意事项

1. AI 翻译结果需要人工审核，尤其是专有名词、数字、引用和 ASR 错误。
2. 处理长视频会产生 API 调用费用，请先使用 --dry-run 并确认字幕数量。
4. 使用 YouTube 下载功能前，请确认视频下载、翻译和转载符合当地法律、平台规则及版权许可。
5. 字幕工具不会自动取得原视频的转载权。

## License

本项目使用 [MIT License](./LICENSE)。使用、修改和分发时请保留版权和许可证声明。

