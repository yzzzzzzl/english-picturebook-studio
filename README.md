# English Picturebook Studio

把原创主题做成英文绘本动画成片的 AI Skill。Python 全自研工作流，**全程只需发 3 句大白话**（无需写任何专业提示词），自动完成双语故事、主角定妆不变脸、5 张全屏分镜、免费英文童声配音、大号双语字幕和最终 MP4。

这是参考 Skill 的 Python 完全重写版：不复用任何原始代码，但功能对齐，并保留素材指纹追踪、局部失效、审批门禁、付费任务安全与恢复等工程内核。

### 来源与归属

本项目的方法论与文档结构参考了开源项目 **ZG-English-Picturebook-v3.1**（Apache-2.0），其 `references/` 文档的部分规则在此沿用；代码为独立重写。原项目 LICENSE 与归属声明随本仓库保留在 `LICENSE`。遵守 Apache-2.0 要求，特此标注修改：本版本将工作流由 Node.js 重写为 Python，并调整了文档与品牌。

## 30 秒上手：发这 3 句就能出片

1. **第 1 句（出故事 + 主角定妆图）**：`帮我做一个「偷藏月亮的小狐狸」的英文绘本视频。`
2. **第 2 句（画 5 张不变脸分镜图）**：`故事和形象没问题，开始画分镜图吧。`
3. **第 3 句（出配音 + 动画 + 字幕成片）**：`分镜没问题，直接生成最终的动画视频吧。`

批量系列：`帮我沿用上一集的小狐狸，批量建 3 集英文绘本系列：小狐狸找星星、小狐狸帮青蛙、小狐狸分苹果。`

## 功能

| 阶段 | 自动完成 |
|---|---|
| 故事与角色 | 原创双语故事、分镜、角色设定、全身定妆锚点图 |
| 场景与配音 | 5 张 9:16 分镜图（锚点一致性）、免费 edge-tts 逐句童声配音 |
| 预览 | 静态插画 + 正式配音 + 双语字幕，按真实朗读时长排时间 |
| 成片 | 动态绘本运镜（FFmpeg zoompan）/ 可选付费图生视频 |
| 交付 | MP4 + 封面 + 英/中/双语 SRT + 可编辑时间线 + 分段视频 |
| 修改 | 改一句只重配音，改图只重该幕，局部失效不整片重做 |

## 两条生成路线

- **本地动态绘本（默认推荐）**：静态图 + 程序化运镜，不调用付费视频 API。会明确标注是「动态绘本 / 程序化动画」，不是 AI 角色真实动作。
- **付费图生视频（可选）**：BytePlus Ark/LAS，需自己的 API Key。开工前展示计划、记录授权额度（请求数/秒数/尝试数，不是金额），提交前台账、响应未知先核对不重发。

## 运行条件

- Python 3.10+；FFmpeg / FFprobe（含 ASS 字幕滤镜）。
- 免费英文配音：`python scripts/workflow.py setup-voice`（安装 edge-tts）。
- 内置音色预设：`kid-cute`（en-US-AnaNeural，默认）、`storyteller-warm`、`british-gentle`、`bilingual-dialogue`。
- 图片生成由调用 Skill 的 AI 用图像工具完成；故事与自然语言修改也由 AI 完成，脚本没有隐藏的文案服务。
- 付费路线需要用户自己的 Ark/LAS 账号、模型权限和额度；默认 `manual-seedance` 不自动提交付费任务。

## 命令速查

```bash
python scripts/workflow.py init <project> --title "..." --route local-motion-book --fast --voice-preset kid-cute
python scripts/workflow.py doctor <project>
python scripts/workflow.py validate <project>
python scripts/workflow.py status <project>
python scripts/workflow.py approve <project> --stage story-and-anchor
python scripts/workflow.py register <project> --kind anchor --file <anchor.png>
python scripts/workflow.py narrate <project>
python scripts/workflow.py preview <project>
python scripts/workflow.py render <project> --motion-book
python scripts/workflow.py run <project> --until final --watch
python scripts/workflow.py invalidate <project> --kind audio --scene 01
```

完整命令与恢复流程见 `references/production-workflow.md`。

## 测试

```bash
python -m unittest discover -s tests -v
```

覆盖故事校验、指纹、局部失效、审批令牌、授权额度和计划生成。模拟逻辑不代表已连通真实付费账号。

## 结构

```text
english-picturebook-studio/
  SKILL.md                 触发条件、默认值、生产流程、边界
  README.md                本说明
  scripts/
    workflow.py           统一 CLI 入口
    project.py            项目状态、指纹、失效、审批、锁
    media.py              素材导入、配音、字幕、FFmpeg 渲染
    provider.py           付费授权、台账、轮询、下载、恢复
    validate_story.py     故事校验
  references/             故事规则、视觉一致性、生产命令、数据契约、付费配置
  assets/profiles/        画幅预设
  examples/               示例故事
  tests/                  单元测试
```

## 边界与许可

- 密钥只放本地 `.env` 或环境变量，绝不进对话、提示词、清单、日志、Git。
- 授权额度是任务数量上限，不是金额上限；费用查服务商账单。
- 时间线 JSON 是可编辑素材清单，不是剪映/ChatCut 原生工程。
- 画面一致性、发音、字体字形覆盖需实际视听检查；结构性检查无法证明。
- Apache-2.0。第三方模型、声音、字体与素材适用各自许可。使用原创、授权或公有领域素材。
