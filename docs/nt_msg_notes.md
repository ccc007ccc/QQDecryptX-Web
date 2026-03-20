# `nt_msg.db` 字段笔记（持续更新）

这份笔记只记录**我们已在样本/代码/日志里看到的“稳定信号”**，并把“推测/待验证项”明确列出来，避免反复试错与误结论。

> 说明：表列名是数字字符串（如 `40010`）。文档里会同时写出我们当前使用的“语义别名”，但一律保留“待验证”态度。


## 0) 最近关键样本（已观测）

用于解释“群聊被拆成会话 / 点进去找不到消息 / 标题像群员昵称”的现象（数值来自真实样本，便于复现推导）：

```text
table=recent_contact_v3_table
rowId=7565495794565524863
chatType(40010)=2
peerUid(40021)="1028278073"           # 纯数字字符串
peerUinAlt(40027)=1                  # 哑值/账户域？需确认
convUin(40002)=559211279             # 群 uin（强信号）
convId(40006)=72057594597139215      # 推测：2^56 + convUin
sendNickName(40093)="三角初音"        # 像“最后发言者昵称”，而非群名
groupNickName(41135)=""              # 为空，但不代表不是群
lastMessagePreview="@卡莉"
```

> 结论：仅凭 `peerUid/sendNickName` 给会话命名/分组会非常不稳定；群聊必须优先看 `convUin/convId`。


## 1) 会话列表：`recent_contact_v3_table`

以下字段来自当前 Web/Android 侧查询习惯（非最终结论）：

- `rowid`：会话行唯一标识（用于 UI 路由/分页 key）
- `40010`（`chatType`）：会话类型（已观察到：`2` 群相关常见；`16` 常见于频道/特殊会话，需单独归类）
- `40021`（`peerUid`）：对端标识（可能是 `u_...`，也可能是纯数字字符串）
- `40030`（`peerUin`）：对端 UIN（整数）
- `40027`（`peerUinAlt`）：疑似“账户域/占位值”（常见 `1/2/3` 这类哑值；>10000 时才更像真实值）
- `40002`（`convUin`）：会话容器 UIN（群聊里常见）
- `40006`（`convId`）：会话容器 ID（群聊强信号之一：高位可能包含类型位）
- `40001`（`sessionId`）：会话 ID（群聊/频道可能会用到）
- `40050`（`lastTime`）：最后一条消息时间（秒级时间戳）
- `40051`（`lastMessageBytes`）：最后一条消息摘要 BLOB（疑似 protobuf），可用于列表预览
- `40093`（`sendNickName`）：昵称（**推测：更像“最后发言者昵称/发送者昵称”**，不适合当作会话标题）
- `40095`（`remarkName`）：备注名
- `41135`（`groupNickName`）：群名（若为空，不代表一定不是群）
- `41110`（`avatarPath`）：头像路径（可能为空/相对路径）


### 1.1 `convId` 位结构（推测）

已观察到一种强规律（待验证覆盖面）：

- `convId >> 56 == 1`
- `convId & ((1<<56)-1) == convUin`

也就是：

```text
convId = (1 << 56) | convUin
low56(convId) == convUin
```

上述样本中：

- `convUin = 559211279`
- `1<<56 = 72057594037927936`
- `convId = 72057594037927936 + 559211279 = 72057594597139215`

**用途（建议）**：

- 在会话层做“群聊快速判定”时，优先使用 `convId` 的高位与低位关系，而不是 `peerUid`。

> ⚠️ 待验证：不同版本/不同会话类型下 `convId` 高位可能不止 `1`；需要采样统计。


### 1.2 “群员被拆分成会话”的现象（推测）

现象描述：

- `recent_contact_v3_table` 中出现看似“群聊”的行（`chatType=2` 且 `convUin/convId` 满足群特征），但 UI 标题却显示为某个群员昵称（`sendNickName`），甚至会出现“一个群被拆成很多会话”的错觉。
- 点进这些“会话”后，消息页容易出现：
  - 映射不到消息表 / 查询条件命中不到消息（表现为返回空或报错）
  - 或只能看到部分类型消息（撤回/通话等），文本缺失

当前推测原因（待验证）：

1) `sendNickName(40093)` 在会话表语义不稳定，可能是“最后消息的发送者昵称”，导致群会话标题像“群员”；
2) 我们用错了“会话 → 消息表”的 where key（例如错误依赖 `peerUid/peerUin`），导致查询命中失败或命中到了别的会话域。

**建议的会话归并策略（推测）**：

- 对于 `convId` 满足群位结构的行，将会话聚合到 `g_<convUin>` 这个“群容器”下展示；
- 将 `sendNickName` 当作“列表摘要：最后发言者”，而不是会话标题；
- 会话标题优先级建议：
  1) `groupNickName(41135)`（若非空）
  2) 其它可能的群信息来源（待探索表）
  3) 兜底：`g_<convUin>`（避免显示成群员昵称造成误导）


## 2) 消息表：`c2c_msg_table` / `group_msg_table`

两张表目前看到的列集合高度相似（都包含 38 列左右），推测是同一套 schema。

常用字段（按现有查询）：

- `rowid`：消息行唯一标识（用于分页 key）
- `40050`（`msgTime`）：消息时间（秒级时间戳，具体含义待确认）
- `40011`（`msgType`）：消息类型（关键！需要建立 msgType → 展示策略的映射）
- `40013`（`sendType`）：发送方向（`1` 常被视为“我发出”，待确认）
- `40020`（`senderUid`）：发送者 uid（群聊中用于区分每条消息的用户名/成员）
- `40090`（`sendMemberName`）：群成员名（群聊优先展示）
- `40093`（`sendNickName`）：发送者昵称（c2c/群聊都可能出现）
- `40033`（`senderUin`）：发送者 UIN（可选）
- `40800`（`content`）：消息内容 BLOB（疑似 protobuf，可能包含文本/富媒体结构）


### 2.1 重要实践：`40800`（content BLOB）

建议每次遇到“无法解析”时至少记录：

- `msgType`
- `length(40800)`（bytes）
- `hex(substr(40800,1,16))`（前缀 16 字节，用于快速聚类）
- 通过启发式提取到的文本片段（若有）

> 目标不是一次性“完整反序列化”，而是建立一套**高性能、可迭代**的适配机制：先分类、后细化。


### 2.2 “会话 → 消息表”映射关键列（来自索引，推测）

从 `docs/schema_smoke.md` 的索引可见（非常关键）：

- `group_msg_table` 存在唯一索引：`(40027, 40003, 40002)`
- `c2c_msg_table` 存在唯一索引：`(40027, 40002, 40005)`

这强烈暗示：

- 群消息的稳定查询 key 可能是 `40002(convUin)` + 若干“账户域/业务域”字段（`40027/40003`），而不是 `convId/peerUid`；
- 私聊消息的稳定查询 key 可能是 `40002/40005` + `40027` 的组合。

> ⚠️ 待验证：`40003/40005` 在 `recent_contact_v3_table` 对应哪一列、是否为常量、以及它们的语义（账户/业务/分表域）。


## 3) 典型问题清单（用于驱动采样）

- 会话能显示预览，但点进消息加载失败：映射 key 不对（where 条件命中不到消息表）
- 群聊点开后只有“通话结束/撤回/戳一戳”等杂项：文本内容提取策略太弱，或 msgType/字段选错
- `database disk image is malformed`：
  - 可能是并发写入/WAL 一致性问题（建议先停止 QQ 再分析；桌面拷贝时带齐 wal/shm）
  - 也可能是极端大 content 页触发的问题（需要更细粒度采样定位）


## 4) 下一步采样方法（建议直接复制到 SQL 页执行）

### 4.1 验证 `convId` 位结构是否稳定

```sql
-- 2^56 = 72057594037927936
-- low56 mask = 72057594037927935
SELECT
  rowid,
  [40010] AS chatType,
  [40002] AS convUin,
  [40006] AS convId,
  ([40006] >> 56) AS hi8,
  ([40006] & 72057594037927935) AS lo56
FROM recent_contact_v3_table
WHERE [40006] IS NOT NULL
ORDER BY [40050] DESC
LIMIT 200;
```

统计匹配率：

```sql
SELECT
  COUNT(*) AS total,
  SUM((([40006] >> 56) = 1) AND (([40006] & 72057594037927935) = [40002])) AS matches
FROM recent_contact_v3_table
WHERE [40006] IS NOT NULL AND [40002] IS NOT NULL;
```


### 4.2 观察“群容器是否被拆分”为多个 recent 行

```sql
SELECT
  [40002] AS convUin,
  COUNT(*) AS recentRows,
  COUNT(DISTINCT [40021]) AS distinctPeerUid,
  COUNT(DISTINCT [40093]) AS distinctSendNick
FROM recent_contact_v3_table
WHERE [40010] = 2 AND [40002] IS NOT NULL
GROUP BY [40002]
ORDER BY recentRows DESC
LIMIT 50;
```

如果某个 `convUin` 的 `recentRows` 明显大于 1，很可能就是“同一群被拆成多个会话”的根源样本。


### 4.3 采样确认：`40027/40003/40005` 是否为“账户/业务常量”

```sql
SELECT
  [40027] AS uinAlt,
  [40003] AS bizOrDomain,
  COUNT(*) AS n
FROM recent_contact_v3_table
GROUP BY [40027], [40003]
ORDER BY n DESC
LIMIT 20;
```

再补一条把 `40005` 带上（若列存在/有值）：

```sql
SELECT
  [40027] AS uinAlt,
  [40005] AS col40005,
  COUNT(*) AS n
FROM recent_contact_v3_table
GROUP BY [40027], [40005]
ORDER BY n DESC
LIMIT 20;
```


### 4.4 针对某个 recent 行，探测消息表命中情况（关键）

先把 recent 行原样取出（填入你的 `rowid`）：

```sql
SELECT *
FROM recent_contact_v3_table
WHERE rowid = 7565495794565524863;
```

然后用其 `convUin(40002)` + `40027` + `40003` 去 probe `group_msg_table`：

```sql
SELECT
  rowid, [40050] AS t, [40011] AS msgType,
  [40090] AS memberName, [40093] AS nick,
  length([40800]) AS bytes
FROM group_msg_table
WHERE [40002] = :convUin AND [40027] = :uinAlt AND [40003] = :domain
ORDER BY rowid DESC
LIMIT 5;
```

如果能命中，再继续验证该会话的消息时间是否接近 `recent.lastTime(40050)`。


### 4.5 建立 msgType 采样统计（先 top N）

```sql
SELECT [40011] AS msgType, COUNT(*) AS n
FROM group_msg_table
WHERE [40002] = :convUin AND [40027] = :uinAlt AND [40003] = :domain
GROUP BY [40011]
ORDER BY n DESC
LIMIT 50;
```


## 5) 频道 / 特殊会话（`chatType=16`）【待专项】

已知：`recent_contact_v3_table` 层面可以看到 `chatType=16` 的会话，但：

- 消息表定位规则未知（可能不是 `c2c_msg_table/group_msg_table`）
- 内容编码/类型体系可能不同

建议：

1) 先把 `chatType=16` 的 recent 行完整导出归档；
2) 对每条会话做“消息表 probe”（对已知大表/服务表逐一试 where key），先找到能命中的表，再谈内容解析。
