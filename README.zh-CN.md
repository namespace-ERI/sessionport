# SessionPort

在 Claude Code、Codex 和 Google Antigravity CLI 之间迁移本地对话。三个客户端各用自己的账号。迁移结束后，可以在目标客户端继续提问，也可以把记录导出，在另一台机器上阅读或导入。

## 在 Mac 上使用

需要 Python 3.9 或更高版本。克隆仓库后可以直接执行 `python3 -m sessionport gui`，也可以安装独立命令。

```sh
pipx install git+https://github.com/namespace-ERI/sessionport.git
sessionport doctor
sessionport gui
```

在窗口里搜索会话标题、项目路径或 ID，选中后可以预览。点击目标客户端按钮即可迁移，再用 **Copy resume command** 复制续聊命令。**Workspace…** 可以把会话绑定到另一个项目目录。没有 Tk 的机器可以用 `sessionport pick` 在终端里选择。

## 指定会话

```sh
sessionport list --from codex --limit 10
sessionport migrate codex:0123abcd --to claude --launch
```

把示例中的 ID 前缀换成列表里实际看到的值。`--launch` 会直接打开目标客户端，省略时会打印续聊命令。`--to` 可选 `claude`、`codex` 或 `antigravity`。用 `--dry-run` 可以预览目标目录、消息数和转换说明，用 `--json` 可以取得目标 UUID、文件路径和续聊命令。重复迁移同一份记录会复用目标会话。

迁移会创建当时的对话快照。比如从 Codex 迁到 Claude Code 后，两边可以独立续聊。要把 Claude Code 的新回复带回 Codex，选择更新后的 Claude Code 会话再迁一次即可。长对话进入模型时，仍受目标客户端的上下文窗口和压缩策略约束。

## 带到另一台机器

```sh
sessionport export codex:0123abcd -o session.json
sessionport export codex:0123abcd --format markdown -o transcript.md
sessionport show codex:0123abcd --format brief
# 在另一台机器的项目目录执行
sessionport migrate session.json --to antigravity --cwd "$PWD"
```

JSON 保存有序的角色和可读消息，换机器后也可以导回原来的客户端。Markdown 适合阅读。`brief` 摘出最初的请求和近几轮对话，超长条目会注明节选。项目代码需要单独带过去。默认会遮盖能识别的凭证格式，人工写在对话里的其他敏感信息仍可能保留。

## 兼容范围

目标是三个本地**原生客户端**能打开的会话。反重力目标为 `agy` 命令行会话，使用独立于 Antigravity 桌面 App 和 IDE 的存储。已有桌面对话可先在 Google CLI 的 `/resume` 选择器中导入，再用 SessionPort 迁出。[Google 官方说明](https://antigravity.google/docs/cli/commands/resume)

用户和助手文字按顺序保存。部分工具活动转为历史文字，附件、内部推理和原客户端的运行状态不会随对话恢复。请看每次迁移实际输出的转换说明，以及[原生验证记录](docs/native-validation.md)。[英文文档](README.md)列出了存储目录、环境变量和开发测试方法。
