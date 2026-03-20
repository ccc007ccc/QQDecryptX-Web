# QQDecryptX Web 调试手册（结构摸底流程）

这套 Python 工具的目标很明确：**快速摸清 `nt_msg.db` 的结构与映射规则**，把“会话 → 消息表 → 消息内容”这条链路彻底跑通，并把结论沉淀到 `docs/`，最终反哺 Android 端重构。


## 0) 准备与安全原则

- **只读**：工具会以只读方式打开数据库，并尽量开启 `query_only`，避免写入与锁风险。
- **一致性建议**（强烈）：分析前尽量让 QQ 不再写入数据库。
  - Android（root）：可考虑先手动退出 QQ 或 `am force-stop com.tencent.mobileqq` 再分析。
  - 桌面：若你是从手机拷出来分析，建议连同 `nt_msg.db-wal` / `nt_msg.db-shm` 一并拷贝。


## 1) 环境搭建

进入目录并安装依赖：

```bash
cd tools/qqdecryptx_web
python -m venv .venv
. .venv/bin/activate
python -m pip install -U pip
python -m pip install -r requirements.txt
```

### Termux / Android（root）额外步骤：编译 ntqqvfs

若要在 Termux 上**原地直读** QQ 沙盒下的 `nt_msg.db`，需要先编译一份可被 `sqlcipher` CLI 加载的 VFS 扩展：

```bash
cd tools/qqdecryptx_web
./scripts/build_ntqqvfs.sh
```

SQLCipher 后端（二选一即可）：

- **Python 后端（优先）**：`pysqlcipher3` / `sqlcipher3`
- **CLI 后端（兜底）**：`sqlcipher` 命令行

> 说明：这两种后端不写进 `requirements.txt`，因为在不同平台（尤其 Termux）安装方式差异很大。


## 2) 配置 `.env`（推荐）

复制环境变量示例：

```bash
cp .env.example .env
```

常用变量：

- `QQDX_DB_PATH`：`nt_msg.db` 的路径
- `QQDX_BEACON_DB_PATH`：`beacon_db_com.tencent.mobileqq` 的路径（用于提取 `nt_uid`）
- `QQDX_NT_UID`：手动指定 `nt_uid`（可跳过 beacon_db）
- `QQDX_KEY`：手动指定 SQLCipher key（可跳过推导）
- `QQDX_HMAC` / `QQDX_PLAINTEXT_HEADER_SIZE`：显式覆盖打开参数（遇到打不开时用于验证假设）


## 3) 先跑通：推导 + 冒烟测试

用于确认：路径能定位、key 能推导、SQLCipher 能打开（最小查询）。

```bash
python scripts/derive_and_smoke.py --show-key
```

如果你已经有 key（或暂时只想做结构导出），也可以仅设置 `QQDX_DB_PATH + QQDX_KEY`，跳过推导。


## 4) 导出 Schema（沉淀为文档）

导出结构到 Markdown（默认输出 `docs/schema.md`）：

```bash
python scripts/dump_schema.py --out docs/schema.md
```

可选：对每张表采样少量行（会更慢，大表也会更重）：

```bash
python scripts/dump_schema.py --sample --sample-rows 8 --out docs/schema.md
```


## 5) 启动 Web UI（边看边记）

```bash
python -m uvicorn qqdecryptx_web.webapp:app --reload --host 0.0.0.0 --port 8000
```

浏览器打开：`http://127.0.0.1:8000`

常用入口：

- 会话列表：`/`
- 全局搜索：`/search`（定位“私聊不在 recent 列表里”的对象/消息）

### Termux / Android（root）提示

如果要**原地直读** `/data/user/0/com.tencent.mobileqq/...`，服务进程需要 root 权限运行。

常见方式：

```bash
su -c 'cd /data/data/com.termux/files/home/QQDecryptX/tools/qqdecryptx_web && . .venv/bin/activate && python -m uvicorn qqdecryptx_web.webapp:app --host 0.0.0.0 --port 8000'
```

> 你也可以只在 root 下跑脚本（导出/采样），Web UI 在非 root 环境看“导出的 markdown/样本”，两种方式都行。


## 6) 建议的“摸底顺序”

1) **会话表**：从 `recent_contact_v3_table` 开始，确认 `chatType / peerUid / convUin / convId / sessionId` 的分布特征。
2) **消息表定位**：验证会话到 `c2c_msg_table` / `group_msg_table` 的映射 key（哪些列是强 key）。
3) **内容适配**：围绕 `40800`（消息内容 BLOB）做分类：
   - 能提取文本的：记录 msgType 与文本样例
   - 不能提取文本的：记录 BLOB 前缀/长度与 UI 呈现策略（“未知也要显示”）
4) **异常样本归档**：把“打不开/很慢/报 malformed”的会话记录下来，保存：
   - recent 行源数据
   - 消息表探测 where 条件
   - 报错堆栈/错误文本


## 7) 文档沉淀

- 字段笔记：见 `docs/nt_msg_notes.md`
- 消息类型笔记：见 `docs/message_types.md`
- Schema 输出：建议放 `docs/schema.md`（由脚本生成）


## 8) 媒体（图片/视频）说明（默认不可用）

发布版默认 **不提供图片/视频预览**，原因：

- 远程 `download` 链接通常需要 `rkey`，但 `rkey` 往往缺失/过期，直连会返回 `invalid rkey`。
- 本地缓存的命名/索引随版本变化明显，离线环境难以稳定映射。

当前策略：

- 消息气泡只展示占位（如 `[图片]`）与媒体引用（可复制）。
- 如需后续适配，请优先收集“源数据”（raw json / blob prefix / fileid/md5/spec）样本。


## 免责声明

本工具仅用于你本人设备上的本地数据结构分析与恢复调试；**不对任何数据丢失、损坏、误解析结果负责**。请在你可接受风险的前提下使用。
