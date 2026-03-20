# NTQQ 消息类型（msgType=40011）分析笔记

本页目标：把 `nt_msg.db` 里的 `msgType(40011)` 做**可迭代**的分类，指导 UI 呈现策略（“能解析就还原，不能解析也不隐藏”）。

> 重要：这里不追求一次性完整反序列化 protobuf，而是走“抽样 → 归类 → 证据沉淀 → 逐步适配”的高性能路线。


## 1) 数据来源与关键字段

消息表（两张 schema 非常接近）：

- `group_msg_table`：群消息
- `c2c_msg_table`：私聊/单聊消息

我们目前用于“类型分析”的关键列：

- `rowid`：消息行 id（用于分页/抽样）
- `40050`：时间戳（秒）
- `40011`：`msgType`（本页主角）
- `40013`：`sendType`（方向；通常 `1` 更像“我发出”，需样本验证）
- `40020`：`senderUid`（群聊里区分成员，必读）
- `40033`：`senderUin`（可选）
- `40090`：`sendMemberName`（群成员名，群聊 UI 优先用它）
- `40093`：`sendNickName`（昵称；群聊/私聊都可能出现）
- `40800`：content BLOB（protobuf wire format 的大头；**只读前缀**用于分类）


## 2) 快速抽样脚本（只读）

脚本：`scripts/analyze_message_types.py`

它会：

1. 仅扫描每表最近 `--limit` 行（默认 5000），在 Python 里统计 `msgType` 分布（避免全表 `GROUP BY`）。
2. 对每个 `msgType` 抽样 `--per-type` 行（默认 3），只读取 `40800` 的前缀 `--prefix-bytes`（默认 1024）：
   - `extract_best_text()`：protobuf 启发式文本提取
   - `asciiProbe` / `asciiRuns`：快速识别图片/语音/url/json/gtip 等特征

运行示例（Termux + root 原地直读）：

```bash
cd tools/qqdecryptx_web
su -c '.venv/bin/python scripts/analyze_message_types.py --limit 5000 --per-type 3 --prefix-bytes 1024 --jsonl'
```

建议：分析前尽量让 QQ 停止写入（例如 `am force-stop com.tencent.mobileqq`），减少 WAL/一致性导致的异常。


## 3) 常见 msgType 的“可见特征”与 UI 建议（基于样本归类）

下面是目前在样本中反复出现、且特征比较稳定的一些类型信号。随着你回传更多 JSONL 样本，这个清单会持续扩展。

### 3.1 `msgType=2`（高频：普通消息载体）

常见特征：

- protobuf 文本提取通常能拿到可读文本（即普通聊天文本）
- 若 `asciiRuns/asciiProbe` 出现：
  - `*.jpg/*.png`、`multimedia.nt.qq.com.cn`、`download?...spec=`：高度疑似图片/富媒体

UI 建议：

- 优先展示 `text(protoProbe)` 作为正文
- 若文本为空但出现图片特征：展示为 `[图片]`（不要丢弃），并允许点开“源数据”
- 群聊里显示发送者：优先 `sendMemberName(40090)`，其次 `sendNickName(40093)`，再其次 `senderUid(40020)`


### 3.2 `msgType=5`（高频：灰条/互动/系统提示载体）

常见特征（可能混在同一个 msgType 下，用 `40800` 内容再细分）：

- `asciiRuns` 出现 `<gtip align="center"> ... expression.jpg ...`：高度疑似“戳一戳/拍一拍”等互动提示
- `asciiRuns` 出现 `{"align":"center","items":[... "type":"url"...]}`：结构化灰条提示（例如关系标识、引导卡片等）

UI 建议：

- 以“居中灰条”样式展示（类似 QQ 原生系统提示）
- 进一步按关键字分类并打 tag：
  - 命中“戳/拍/抱/敲”等：`[戳一戳]`
  - 命中“撤回”相关：`[撤回]`
  - 命中“语音通话/视频通话/通话结束”相关：`[通话]`
- **即使未识别也不隐藏**：展示 `[未解析] type=5 bytes=... prefix=...` + “查看源数据”


### 3.3 `msgType=11`（常见：模板/卡片/公告类）

常见特征：

- `asciiRuns` 中出现 JSON，并包含 `app` / `meta` / `banner` / `desc` 等字段

UI 建议：

- 以“卡片消息”样式展示：主标题（若能提取）+ `[卡片]` tag
- 如果只拿到 JSON 片段：展示为 `[卡片/模板消息]`，并提供“源数据”展开


## 4) “未知类型”不隐藏：统一兜底策略（强制）

当 `msgType` 无法识别、或 `40800` 内容解析失败时：

- 列表/消息页必须展示一条可见占位：
  - `[未解析] type=<msgType> bytes=<len> prefix=<n>`
- 提供快速入口：
  - 长按 → 复制 JSONL 样本
  - 查看 `40800` 的 `hex16` / `asciiRuns`（只展示前缀，不要全量 dump）

这样才能在不牺牲性能的前提下，把适配迭代变成“样本驱动”。

