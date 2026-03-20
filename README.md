# QQDecryptX Web（数据库结构调试工具）

这是一个 **Python Web UI**，用于更高效地查看与调试 NTQQ 的 `nt_msg.db`（SQLCipher）。

定位：本工具面向 **你本人设备上的本地自有数据**，用于恢复/分析/适配调试（结构摸底），并将结论沉淀为文档，
最终反哺 Android 端的高性能重构。

> 声明：本项目仅供学习研究与个人数据恢复用途。请勿用于任何非法用途或侵犯他人隐私/权益的行为。

## 维护者

- GitHub：`ccc007ccc`

目标：

- 更快理解数据库结构，便于定位会话/群聊映射问题
- 提供表结构浏览、分页查看、会话/消息气泡视图、诊断信息导出
- 媒体预览：**默认不可用**（本仓库发布版仅展示占位与媒体引用）。
  - 远程 download URL 通常需要 `rkey`，但 `rkey` 往往缺失/过期，直连会返回 `invalid rkey`。
  - 本地缓存的命名/索引在不同版本差异较大，离线环境难以稳定映射。
  - 当前策略：不尝试预览图片/视频，仅展示 `md5/fileid/spec` 等元信息并提供“复制媒体链接/源数据”。
- 边调试边沉淀 `docs/` 下的结构解析文档，最终反哺 Android 端重构

文档入口：

- 调试流程：[`docs/README.md`](docs/README.md)
- 字段笔记：[`docs/nt_msg_notes.md`](docs/nt_msg_notes.md)
- Schema 导出（样本）：[`docs/schema_smoke.md`](docs/schema_smoke.md)


## 适配状态（持续更新）

已适配：

- 会话列表：读取 `recent_contact_v3_table`（按 `rowid` 分页/排序）
- 群聊（部分）：可识别 `convUin/convId` 形态并在侧边栏标注为 `g_<convUin>`
- 频道（`chatType=16`）：会话可见（列表层），但消息表/详情映射仍待专项适配
- 频道页（占位）：`/channels`（仅列表 + 源数据采样，避免误触慢失败）
- 搜索：
  - 会话搜索：按标题/peer/备注/群名等字段过滤（后端 query + 前端快速过滤）
  - 全局搜索：`/search`（联系人 + 私聊消息文本，解决“私聊不在 recent 列表里”）
  - 消息搜索：支持关键字扫描（可选深度模式，成本更高）
- 消息类型（启发式摘要，未知不隐藏）：
  - 文本：从 `40800` Protobuf 里提取可读字符串预览
  - 图片/视频：`[图片]`（预览默认不可用；仅展示占位、元信息与可复制的媒体引用）
  - 撤回：`[撤回]`
  - 戳一戳/拍一拍：`[戳一戳]`
  - 通话结束：`[通话]`
  - 未知：`[未解析] type/bytes/prefix`（便于回传样本做适配）

未适配 / 待完善：

- 群聊映射稳定性：存在“群员被拆成会话/点进会话找不到消息表”的样本（见：[`docs/nt_msg_notes.md`](docs/nt_msg_notes.md)）
- 频道（`chatType=16`）消息表定位与内容编码（建议单独建页与样本归档）
- 富媒体原生渲染（图片/语音/视频/文件）：仅做“可预览则预览”的轻量适配，缺少完整解码/缓存/网络拉取策略
- 完整 Protobuf 语义解析：目前只做字符串提取 + 少量关键词/前缀规则
- 大库极限性能：后端查询仍需针对索引列与 keyset 进一步收敛（避免误触大范围扫描）


## 启动（开发模式）

1) 安装依赖（建议使用虚拟环境）：

```bash
cd QQDecryptX-Web
python -m venv .venv
. .venv/bin/activate
python -m pip install -U pip
python -m pip install -r requirements.txt
```

2) 启动：

```bash
python -m uvicorn qqdecryptx_web.webapp:app --reload --host 0.0.0.0 --port 8000
```

浏览器打开：

- `http://127.0.0.1:8000`

### Termux / Android（root）说明

如果你要**原地直读** `/data/user/0/com.tencent.mobileqq/...` 下的数据库文件，需要 root 权限启动服务进程，例如：

```bash
su -c 'cd /data/data/com.termux/files/home/QQDecryptX-Web && python -m uvicorn qqdecryptx_web.webapp:app --host 0.0.0.0 --port 8000'
```

> 建议在分析前让 QQ 不再写入数据库（手动退出或 force-stop），并尽量只读打开，避免 WAL/锁带来的不一致与风险。

#### ntqqvfs（Termux 必需）

NTQQ 的 `nt_msg.db` 带有自定义前缀头，Termux 的 `sqlcipher` 需要通过 **自定义 VFS（ntqqvfs）** 才能原地只读打开。

先编译一次（产物默认写到 `native/libntqqvfs_ext.so`）：

```bash
cd QQDecryptX-Web
./scripts/build_ntqqvfs.sh
```

如需指定自定义路径，可设置环境变量：

- `QQDX_NTQQVFS_SO=/abs/path/to/libntqqvfs_ext.so`

## SQLCipher 打开说明

`nt_msg.db` 是 SQLCipher 数据库。Web 工具支持两种后端（自动择优）：

1) Python 后端：`pysqlcipher3`（优先）
2) CLI 后端：`sqlcipher` 命令行（兜底）

若两者都不可用，页面会提示安装方式与下一步操作。

### 桌面分析提示

如果你在桌面环境分析从手机拷出的数据库，建议同时拷贝：

- `nt_msg.db`
- `nt_msg.db-wal`
- `nt_msg.db-shm`

避免因为 WAL 不完整导致“malformed/读取不全”等问题。


## 环境变量（可选）

复制一份示例：

```bash
cp .env.example .env
```

常用项：

- `QQDX_DB_PATH`：显式指定 `nt_msg.db` 路径
- `QQDX_BEACON_DB_PATH`：显式指定 `beacon_db_com.tencent.mobileqq` 路径
- `QQDX_NT_UID`：显式指定 `nt_uid`（跳过 beacon_db 扫描）
- `QQDX_KEY`：显式指定 SQLCipher key（跳过推导）

更多变量见：[`./.env.example`](.env.example)


## 脚本工具

- `scripts/derive_and_smoke.py`：推导 key + SQLCipher 冒烟
- `scripts/dump_schema.py`：导出 schema 到 Markdown（建议输出到 `docs/schema.md`）
- `scripts/analyze_message_types.py`：统计 `msgType(40011)` 分布并抽样（用于快速归类消息类型）


## 安全原则

- 只读：工具会以只读方式打开数据库（并尝试开启 `query_only`），避免写入与锁风险。
- 调试用途：该 Web UI 仅用于你自己的本地数据结构分析与适配调试。


## 免责声明

本工具仅用于你本人设备上的本地数据结构分析与恢复调试；请确保你对目标数据拥有合法使用权。

本工具仅供 **学习/研究** 与个人数据恢复调试用途。严禁用于任何侵犯他人权益或违反法律法规的用途。

工具遵循“只读”原则并尽力降低风险，但不同系统/ROM/SQLCipher 实现差异客观存在，因此：

- 不保证：数据完整性、解析准确性、以及任何特定结果
- 不承担：因使用本工具导致的任何直接或间接损失（包括但不限于数据损坏、应用异常、设备异常等）

继续使用即视为你已理解并自愿承担全部风险。


## 商标声明

- “QQ”“腾讯”“Tencent”等为其各自权利人所有的商标或注册商标。
- 本项目与腾讯无关，亦未获得其任何形式的授权或背书；本仓库不包含任何官方 Logo/素材。

## License

本工具作为 QQDecryptX 的一部分，以 Apache-2.0 协议开源，详见仓库根目录的 [`LICENSE`](../../LICENSE)。
