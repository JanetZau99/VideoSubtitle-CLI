# 工作区说明

每个字幕项目使用一个独立目录。默认目录名格式为：

```text
<视频名>__<源语言>-<目标语言>__<字幕模式>
```

例如 `video__en-zh-CN__bilingual`。同一视频翻译成不同语言时会自动分开；需要自定义项目名时使用 `--project-name`，需要指定完整路径时使用 `--work-dir`。

目录内容：

```text
work/<project_slug>/
├─ source/        URL 下载的原始视频和源字幕
├─ intermediate/  bilingual.srt、translation_cache.json
├─ review/        qa.json、review_required.csv 和人工备注
├─ output/        bilingual.ass、硬字幕视频和预览
├─ logs/          预留的命令和错误日志
└─ manifest.json  项目配置、来源映射和审核状态
```

本地输入视频和源 SRT 可以留在项目根目录；程序不会重复复制它们。工作区内容默认不提交到版本库。
