# NTQQ 数据库 Schema（自动导出）
- 数据库：`nt_msg.db`
- 路径：`$QQDX_DB_PATH`（示例）
- hmac：`HMAC_SHA1`
- plaintext_header_size：`1024`

> 注意：这是调试用结构导出。大表（消息表）默认不会做全量统计。

## 对象列表（33）

- `ark_to_markdown_config_table` (table)
- `c2c_msg_flow_table` (table)
- `c2c_msg_table` (table)
- `c2c_temp_msg_flow_table` (table)
- `c2c_temp_msg_table` (table)
- `data_line_import_status` (table)
- `dataline_flow_table` (table)
- `dataline_msg_table` (table)
- `discuss_msg_flow_table` (table)
- `discuss_msg_table` (table)
- `draft_storage_table_v1` (table)
- `eventflow_seq_storage_table` (table)
- `game_msg_config_table` (table)
- `group_at_me_msg` (table)
- `group_msg_flow_table` (table)
- `group_msg_table` (table)
- `hidden_session_storage_table_v1` (table)
- `import_cur_record_table` (table)
- `import_record_table` (table)
- `import_status_table` (table)
- `kv_tofu_msg_table` (table)
- `msg_unread_info_table` (table)
- `nearby_pro_contact_list_table` (table)
- `nt_kv_storage_table` (table)
- `nt_uid_mapping_table` (table)
- `pai_yi_pai_msg_id_table` (table)
- `recent_contact_delete_storage` (table)
- `recent_contact_top_table` (table)
- `recent_contact_v3_table` (table)
- `search_history` (table)
- `service_assistant_contact` (table)
- `service_assistant_msg_table` (table)
- `them_module_storage_table_v1` (table)

## ark_to_markdown_config_table (table)

```sql
CREATE TABLE ark_to_markdown_config_table([43001] TEXT PRIMARY KEY,[43002] BLOB)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `43001` | `TEXT` | 0 | None | 1 |
| 1 | `43002` | `BLOB` | 0 | None | 0 |

**索引**

- `ark_to_markdown_config_table_idx43001` unique=0 origin=c
  - cols: `43001`
- `sqlite_autoindex_ark_to_markdown_config_table_1` unique=1 origin=pk
  - cols: `43001`

- max(rowid)：`30`


## c2c_msg_flow_table (table)

```sql
CREATE TABLE c2c_msg_flow_table([41711] INTEGER PRIMARY KEY,[41712] INTEGER,[41713] BLOB)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `41711` | `INTEGER` | 0 | None | 1 |
| 1 | `41712` | `INTEGER` | 0 | None | 0 |
| 2 | `41713` | `BLOB` | 0 | None | 0 |

- max(rowid)：`None`


## c2c_msg_table (table)

```sql
CREATE TABLE c2c_msg_table([40001] INTEGER PRIMARY KEY,[40002] INTEGER,[40003] INTEGER,[40010] INTEGER,[40011] INTEGER,[40012] INTEGER,[40013] INTEGER,[40020] TEXT,[40026] INTEGER,[40021] TEXT,[40027] INTEGER,[40040] INTEGER,[40041] INTEGER,[40050] INTEGER,[40052] INTEGER,[40090] TEXT,[40093] TEXT,[40800] BLOB,[40900] BLOB,[40105] INTEGER,[40005] INTEGER,[40058] INTEGER,[40006] INTEGER,[40100] INTEGER,[40600] BLOB,[40060] INTEGER,[40850] INTEGER,[40851] INTEGER,[40601] BLOB,[40801] BLOB,[40605] BLOB,[40030] INTEGER,[40033] INTEGER,[40062] BLOB,[40083] INTEGER,[40084] INTEGER, [40008] INTEGER, [40009] INTEGER)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `40001` | `INTEGER` | 0 | None | 1 |
| 1 | `40002` | `INTEGER` | 0 | None | 0 |
| 2 | `40003` | `INTEGER` | 0 | None | 0 |
| 3 | `40010` | `INTEGER` | 0 | None | 0 |
| 4 | `40011` | `INTEGER` | 0 | None | 0 |
| 5 | `40012` | `INTEGER` | 0 | None | 0 |
| 6 | `40013` | `INTEGER` | 0 | None | 0 |
| 7 | `40020` | `TEXT` | 0 | None | 0 |
| 8 | `40026` | `INTEGER` | 0 | None | 0 |
| 9 | `40021` | `TEXT` | 0 | None | 0 |
| 10 | `40027` | `INTEGER` | 0 | None | 0 |
| 11 | `40040` | `INTEGER` | 0 | None | 0 |
| 12 | `40041` | `INTEGER` | 0 | None | 0 |
| 13 | `40050` | `INTEGER` | 0 | None | 0 |
| 14 | `40052` | `INTEGER` | 0 | None | 0 |
| 15 | `40090` | `TEXT` | 0 | None | 0 |
| 16 | `40093` | `TEXT` | 0 | None | 0 |
| 17 | `40800` | `BLOB` | 0 | None | 0 |
| 18 | `40900` | `BLOB` | 0 | None | 0 |
| 19 | `40105` | `INTEGER` | 0 | None | 0 |
| 20 | `40005` | `INTEGER` | 0 | None | 0 |
| 21 | `40058` | `INTEGER` | 0 | None | 0 |
| 22 | `40006` | `INTEGER` | 0 | None | 0 |
| 23 | `40100` | `INTEGER` | 0 | None | 0 |
| 24 | `40600` | `BLOB` | 0 | None | 0 |
| 25 | `40060` | `INTEGER` | 0 | None | 0 |
| 26 | `40850` | `INTEGER` | 0 | None | 0 |
| 27 | `40851` | `INTEGER` | 0 | None | 0 |
| 28 | `40601` | `BLOB` | 0 | None | 0 |
| 29 | `40801` | `BLOB` | 0 | None | 0 |
| 30 | `40605` | `BLOB` | 0 | None | 0 |
| 31 | `40030` | `INTEGER` | 0 | None | 0 |
| 32 | `40033` | `INTEGER` | 0 | None | 0 |
| 33 | `40062` | `BLOB` | 0 | None | 0 |
| 34 | `40083` | `INTEGER` | 0 | None | 0 |
| 35 | `40084` | `INTEGER` | 0 | None | 0 |
| 36 | `40008` | `INTEGER` | 0 | None | 0 |
| 37 | `40009` | `INTEGER` | 0 | None | 0 |

**索引**

- `c2c_msg_table_idx40027_40002_40005` unique=1 origin=c
  - cols: `40027`, `40002`, `40005`
- `c2c_msg_table_idx40011_40012_40027` unique=0 origin=c
  - cols: `40011`, `40012`, `40027`
- `c2c_msg_table_idx40027_40058` unique=0 origin=c
  - cols: `40027`, `40058`
- `c2c_msg_table_idx40027_40050` unique=0 origin=c
  - cols: `40027`, `40050`
- `c2c_msg_table_idx40027_40003` unique=0 origin=c
  - cols: `40027`, `40003`

- max(rowid)：`7617992925160707272`


## c2c_temp_msg_flow_table (table)

```sql
CREATE TABLE c2c_temp_msg_flow_table([41711] INTEGER PRIMARY KEY,[41712] INTEGER,[41713] BLOB)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `41711` | `INTEGER` | 0 | None | 1 |
| 1 | `41712` | `INTEGER` | 0 | None | 0 |
| 2 | `41713` | `BLOB` | 0 | None | 0 |

- max(rowid)：`None`


## c2c_temp_msg_table (table)

```sql
CREATE TABLE c2c_temp_msg_table([40001] INTEGER PRIMARY KEY,[40002] INTEGER,[40003] INTEGER,[40010] INTEGER,[40011] INTEGER,[40012] INTEGER,[40013] INTEGER,[40020] TEXT,[40026] INTEGER,[40021] TEXT,[40027] INTEGER,[40040] INTEGER,[40041] INTEGER,[40050] INTEGER,[40052] INTEGER,[40090] TEXT,[40093] TEXT,[40800] BLOB,[40900] BLOB,[40105] INTEGER,[40005] INTEGER,[40058] INTEGER,[40006] INTEGER,[40100] INTEGER,[40600] BLOB,[40060] INTEGER,[40850] INTEGER,[40851] INTEGER,[40601] BLOB,[40801] BLOB,[40605] BLOB,[40030] INTEGER,[40033] INTEGER,[40062] BLOB,[40083] INTEGER,[40084] INTEGER, [40008] INTEGER, [40009] INTEGER)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `40001` | `INTEGER` | 0 | None | 1 |
| 1 | `40002` | `INTEGER` | 0 | None | 0 |
| 2 | `40003` | `INTEGER` | 0 | None | 0 |
| 3 | `40010` | `INTEGER` | 0 | None | 0 |
| 4 | `40011` | `INTEGER` | 0 | None | 0 |
| 5 | `40012` | `INTEGER` | 0 | None | 0 |
| 6 | `40013` | `INTEGER` | 0 | None | 0 |
| 7 | `40020` | `TEXT` | 0 | None | 0 |
| 8 | `40026` | `INTEGER` | 0 | None | 0 |
| 9 | `40021` | `TEXT` | 0 | None | 0 |
| 10 | `40027` | `INTEGER` | 0 | None | 0 |
| 11 | `40040` | `INTEGER` | 0 | None | 0 |
| 12 | `40041` | `INTEGER` | 0 | None | 0 |
| 13 | `40050` | `INTEGER` | 0 | None | 0 |
| 14 | `40052` | `INTEGER` | 0 | None | 0 |
| 15 | `40090` | `TEXT` | 0 | None | 0 |
| 16 | `40093` | `TEXT` | 0 | None | 0 |
| 17 | `40800` | `BLOB` | 0 | None | 0 |
| 18 | `40900` | `BLOB` | 0 | None | 0 |
| 19 | `40105` | `INTEGER` | 0 | None | 0 |
| 20 | `40005` | `INTEGER` | 0 | None | 0 |
| 21 | `40058` | `INTEGER` | 0 | None | 0 |
| 22 | `40006` | `INTEGER` | 0 | None | 0 |
| 23 | `40100` | `INTEGER` | 0 | None | 0 |
| 24 | `40600` | `BLOB` | 0 | None | 0 |
| 25 | `40060` | `INTEGER` | 0 | None | 0 |
| 26 | `40850` | `INTEGER` | 0 | None | 0 |
| 27 | `40851` | `INTEGER` | 0 | None | 0 |
| 28 | `40601` | `BLOB` | 0 | None | 0 |
| 29 | `40801` | `BLOB` | 0 | None | 0 |
| 30 | `40605` | `BLOB` | 0 | None | 0 |
| 31 | `40030` | `INTEGER` | 0 | None | 0 |
| 32 | `40033` | `INTEGER` | 0 | None | 0 |
| 33 | `40062` | `BLOB` | 0 | None | 0 |
| 34 | `40083` | `INTEGER` | 0 | None | 0 |
| 35 | `40084` | `INTEGER` | 0 | None | 0 |
| 36 | `40008` | `INTEGER` | 0 | None | 0 |
| 37 | `40009` | `INTEGER` | 0 | None | 0 |

**索引**

- `c2c_temp_msg_table_idx40027_40002_40005` unique=1 origin=c
  - cols: `40027`, `40002`, `40005`
- `c2c_temp_msg_table_idx40011_40012_40027` unique=0 origin=c
  - cols: `40011`, `40012`, `40027`
- `c2c_temp_msg_table_idx40027_40058` unique=0 origin=c
  - cols: `40027`, `40058`
- `c2c_temp_msg_table_idx40027_40050` unique=0 origin=c
  - cols: `40027`, `40050`
- `c2c_temp_msg_table_idx40027_40003` unique=0 origin=c
  - cols: `40027`, `40003`

- max(rowid)：`7574785373535279687`


## data_line_import_status (table)

```sql
CREATE TABLE data_line_import_status([50117] TEXT PRIMARY KEY,[50156] BLOB)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `50117` | `TEXT` | 0 | None | 1 |
| 1 | `50156` | `BLOB` | 0 | None | 0 |

**索引**

- `data_line_import_status_idx50117` unique=0 origin=c
  - cols: `50117`
- `sqlite_autoindex_data_line_import_status_1` unique=1 origin=pk
  - cols: `50117`

- max(rowid)：`None`


## dataline_flow_table (table)

```sql
CREATE TABLE dataline_flow_table([41711] INTEGER PRIMARY KEY,[41712] INTEGER,[41713] BLOB)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `41711` | `INTEGER` | 0 | None | 1 |
| 1 | `41712` | `INTEGER` | 0 | None | 0 |
| 2 | `41713` | `BLOB` | 0 | None | 0 |

- max(rowid)：`None`


## dataline_msg_table (table)

```sql
CREATE TABLE dataline_msg_table([40001] INTEGER PRIMARY KEY,[40002] INTEGER,[40003] INTEGER,[40010] INTEGER,[40011] INTEGER,[40012] INTEGER,[40013] INTEGER,[40020] TEXT,[40026] INTEGER,[40021] TEXT,[40027] INTEGER,[40040] INTEGER,[40041] INTEGER,[40050] INTEGER,[40052] INTEGER,[40090] TEXT,[40093] TEXT,[40800] BLOB,[40900] BLOB,[40105] INTEGER,[40005] INTEGER,[40058] INTEGER,[40006] INTEGER,[40100] INTEGER,[40600] BLOB,[40060] INTEGER,[40850] INTEGER,[40851] INTEGER,[40601] BLOB,[40801] BLOB,[40605] BLOB,[40030] INTEGER,[40033] INTEGER,[40062] BLOB,[40083] INTEGER,[40084] INTEGER, [40008] INTEGER, [40009] INTEGER)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `40001` | `INTEGER` | 0 | None | 1 |
| 1 | `40002` | `INTEGER` | 0 | None | 0 |
| 2 | `40003` | `INTEGER` | 0 | None | 0 |
| 3 | `40010` | `INTEGER` | 0 | None | 0 |
| 4 | `40011` | `INTEGER` | 0 | None | 0 |
| 5 | `40012` | `INTEGER` | 0 | None | 0 |
| 6 | `40013` | `INTEGER` | 0 | None | 0 |
| 7 | `40020` | `TEXT` | 0 | None | 0 |
| 8 | `40026` | `INTEGER` | 0 | None | 0 |
| 9 | `40021` | `TEXT` | 0 | None | 0 |
| 10 | `40027` | `INTEGER` | 0 | None | 0 |
| 11 | `40040` | `INTEGER` | 0 | None | 0 |
| 12 | `40041` | `INTEGER` | 0 | None | 0 |
| 13 | `40050` | `INTEGER` | 0 | None | 0 |
| 14 | `40052` | `INTEGER` | 0 | None | 0 |
| 15 | `40090` | `TEXT` | 0 | None | 0 |
| 16 | `40093` | `TEXT` | 0 | None | 0 |
| 17 | `40800` | `BLOB` | 0 | None | 0 |
| 18 | `40900` | `BLOB` | 0 | None | 0 |
| 19 | `40105` | `INTEGER` | 0 | None | 0 |
| 20 | `40005` | `INTEGER` | 0 | None | 0 |
| 21 | `40058` | `INTEGER` | 0 | None | 0 |
| 22 | `40006` | `INTEGER` | 0 | None | 0 |
| 23 | `40100` | `INTEGER` | 0 | None | 0 |
| 24 | `40600` | `BLOB` | 0 | None | 0 |
| 25 | `40060` | `INTEGER` | 0 | None | 0 |
| 26 | `40850` | `INTEGER` | 0 | None | 0 |
| 27 | `40851` | `INTEGER` | 0 | None | 0 |
| 28 | `40601` | `BLOB` | 0 | None | 0 |
| 29 | `40801` | `BLOB` | 0 | None | 0 |
| 30 | `40605` | `BLOB` | 0 | None | 0 |
| 31 | `40030` | `INTEGER` | 0 | None | 0 |
| 32 | `40033` | `INTEGER` | 0 | None | 0 |
| 33 | `40062` | `BLOB` | 0 | None | 0 |
| 34 | `40083` | `INTEGER` | 0 | None | 0 |
| 35 | `40084` | `INTEGER` | 0 | None | 0 |
| 36 | `40008` | `INTEGER` | 0 | None | 0 |
| 37 | `40009` | `INTEGER` | 0 | None | 0 |

**索引**

- `dataline_msg_table_idx40027_40002_40005` unique=1 origin=c
  - cols: `40027`, `40002`, `40005`
- `dataline_msg_table_idx40011_40012_40027` unique=0 origin=c
  - cols: `40011`, `40012`, `40027`
- `dataline_msg_table_idx40027_40058` unique=0 origin=c
  - cols: `40027`, `40058`
- `dataline_msg_table_idx40027_40050` unique=0 origin=c
  - cols: `40027`, `40050`
- `dataline_msg_table_idx40027_40003` unique=0 origin=c
  - cols: `40027`, `40003`

- max(rowid)：`7542851223041465971`


## discuss_msg_flow_table (table)

```sql
CREATE TABLE discuss_msg_flow_table([41711] INTEGER PRIMARY KEY,[41712] INTEGER,[41713] BLOB)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `41711` | `INTEGER` | 0 | None | 1 |
| 1 | `41712` | `INTEGER` | 0 | None | 0 |
| 2 | `41713` | `BLOB` | 0 | None | 0 |

- max(rowid)：`None`


## discuss_msg_table (table)

```sql
CREATE TABLE discuss_msg_table([40001] INTEGER PRIMARY KEY,[40002] INTEGER,[40003] INTEGER,[40010] INTEGER,[40011] INTEGER,[40012] INTEGER,[40013] INTEGER,[40020] TEXT,[40026] INTEGER,[40021] TEXT,[40027] INTEGER,[40040] INTEGER,[40041] INTEGER,[40050] INTEGER,[40052] INTEGER,[40090] TEXT,[40093] TEXT,[40800] BLOB,[40900] BLOB,[40105] INTEGER,[40005] INTEGER,[40058] INTEGER,[40100] INTEGER,[40600] BLOB,[40060] INTEGER,[40094] TEXT,[40030] INTEGER,[40033] INTEGER)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `40001` | `INTEGER` | 0 | None | 1 |
| 1 | `40002` | `INTEGER` | 0 | None | 0 |
| 2 | `40003` | `INTEGER` | 0 | None | 0 |
| 3 | `40010` | `INTEGER` | 0 | None | 0 |
| 4 | `40011` | `INTEGER` | 0 | None | 0 |
| 5 | `40012` | `INTEGER` | 0 | None | 0 |
| 6 | `40013` | `INTEGER` | 0 | None | 0 |
| 7 | `40020` | `TEXT` | 0 | None | 0 |
| 8 | `40026` | `INTEGER` | 0 | None | 0 |
| 9 | `40021` | `TEXT` | 0 | None | 0 |
| 10 | `40027` | `INTEGER` | 0 | None | 0 |
| 11 | `40040` | `INTEGER` | 0 | None | 0 |
| 12 | `40041` | `INTEGER` | 0 | None | 0 |
| 13 | `40050` | `INTEGER` | 0 | None | 0 |
| 14 | `40052` | `INTEGER` | 0 | None | 0 |
| 15 | `40090` | `TEXT` | 0 | None | 0 |
| 16 | `40093` | `TEXT` | 0 | None | 0 |
| 17 | `40800` | `BLOB` | 0 | None | 0 |
| 18 | `40900` | `BLOB` | 0 | None | 0 |
| 19 | `40105` | `INTEGER` | 0 | None | 0 |
| 20 | `40005` | `INTEGER` | 0 | None | 0 |
| 21 | `40058` | `INTEGER` | 0 | None | 0 |
| 22 | `40100` | `INTEGER` | 0 | None | 0 |
| 23 | `40600` | `BLOB` | 0 | None | 0 |
| 24 | `40060` | `INTEGER` | 0 | None | 0 |
| 25 | `40094` | `TEXT` | 0 | None | 0 |
| 26 | `40030` | `INTEGER` | 0 | None | 0 |
| 27 | `40033` | `INTEGER` | 0 | None | 0 |

**索引**

- `discuss_msg_table_idx40027_40003_40002` unique=1 origin=c
  - cols: `40027`, `40003`, `40002`
- `discuss_msg_table_idx40011_40012_40027` unique=0 origin=c
  - cols: `40011`, `40012`, `40027`
- `discuss_msg_table_idx40027_40058` unique=0 origin=c
  - cols: `40027`, `40058`
- `discuss_msg_table_idx40027_40003` unique=0 origin=c
  - cols: `40027`, `40003`

- max(rowid)：`None`


## draft_storage_table_v1 (table)

```sql
CREATE TABLE draft_storage_table_v1([43001] TEXT PRIMARY KEY,[43002] BLOB)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `43001` | `TEXT` | 0 | None | 1 |
| 1 | `43002` | `BLOB` | 0 | None | 0 |

**索引**

- `draft_storage_table_v1_idx43001` unique=0 origin=c
  - cols: `43001`
- `sqlite_autoindex_draft_storage_table_v1_1` unique=1 origin=pk
  - cols: `43001`

- max(rowid)：`None`


## eventflow_seq_storage_table (table)

```sql
CREATE TABLE eventflow_seq_storage_table([48901] TEXT PRIMARY KEY,[48902] BLOB)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `48901` | `TEXT` | 0 | None | 1 |
| 1 | `48902` | `BLOB` | 0 | None | 0 |

**索引**

- `sqlite_autoindex_eventflow_seq_storage_table_1` unique=1 origin=pk
  - cols: `48901`

- max(rowid)：`143`


## game_msg_config_table (table)

```sql
CREATE TABLE game_msg_config_table([48901] TEXT PRIMARY KEY,[48902] BLOB)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `48901` | `TEXT` | 0 | None | 1 |
| 1 | `48902` | `BLOB` | 0 | None | 0 |

**索引**

- `sqlite_autoindex_game_msg_config_table_1` unique=1 origin=pk
  - cols: `48901`

- max(rowid)：`2`


## group_at_me_msg (table)

```sql
CREATE TABLE group_at_me_msg([40001] INTEGER PRIMARY KEY,[40027] INTEGER,[40020] TEXT,[40100] INTEGER,[40050] INTEGER,[40003] INTEGER)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `40001` | `INTEGER` | 0 | None | 1 |
| 1 | `40027` | `INTEGER` | 0 | None | 0 |
| 2 | `40020` | `TEXT` | 0 | None | 0 |
| 3 | `40100` | `INTEGER` | 0 | None | 0 |
| 4 | `40050` | `INTEGER` | 0 | None | 0 |
| 5 | `40003` | `INTEGER` | 0 | None | 0 |

**索引**

- `group_at_me_msg_idx40050_40001` unique=0 origin=c
  - cols: `40050`, `40001`
- `group_at_me_msg_idx40027_40003_40001` unique=0 origin=c
  - cols: `40027`, `40003`, `40001`

- max(rowid)：`7617868428262756058`


## group_msg_flow_table (table)

```sql
CREATE TABLE group_msg_flow_table([41711] INTEGER PRIMARY KEY,[41712] INTEGER,[41713] BLOB)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `41711` | `INTEGER` | 0 | None | 1 |
| 1 | `41712` | `INTEGER` | 0 | None | 0 |
| 2 | `41713` | `BLOB` | 0 | None | 0 |

- max(rowid)：`77098`


## group_msg_table (table)

```sql
CREATE TABLE group_msg_table([40001] INTEGER PRIMARY KEY,[40002] INTEGER,[40003] INTEGER,[40010] INTEGER,[40011] INTEGER,[40012] INTEGER,[40013] INTEGER,[40020] TEXT,[40026] INTEGER,[40021] TEXT,[40027] INTEGER,[40040] INTEGER,[40041] INTEGER,[40050] INTEGER,[40052] INTEGER,[40090] TEXT,[40093] TEXT,[40800] BLOB,[40900] BLOB,[40105] INTEGER,[40005] INTEGER,[40058] INTEGER,[40006] INTEGER,[40100] INTEGER,[40600] BLOB,[40060] INTEGER,[40850] INTEGER,[40851] INTEGER,[40601] BLOB,[40801] BLOB,[40605] BLOB,[40030] INTEGER,[40033] INTEGER,[40062] BLOB,[40083] INTEGER,[40084] INTEGER, [40008] INTEGER, [40009] INTEGER)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `40001` | `INTEGER` | 0 | None | 1 |
| 1 | `40002` | `INTEGER` | 0 | None | 0 |
| 2 | `40003` | `INTEGER` | 0 | None | 0 |
| 3 | `40010` | `INTEGER` | 0 | None | 0 |
| 4 | `40011` | `INTEGER` | 0 | None | 0 |
| 5 | `40012` | `INTEGER` | 0 | None | 0 |
| 6 | `40013` | `INTEGER` | 0 | None | 0 |
| 7 | `40020` | `TEXT` | 0 | None | 0 |
| 8 | `40026` | `INTEGER` | 0 | None | 0 |
| 9 | `40021` | `TEXT` | 0 | None | 0 |
| 10 | `40027` | `INTEGER` | 0 | None | 0 |
| 11 | `40040` | `INTEGER` | 0 | None | 0 |
| 12 | `40041` | `INTEGER` | 0 | None | 0 |
| 13 | `40050` | `INTEGER` | 0 | None | 0 |
| 14 | `40052` | `INTEGER` | 0 | None | 0 |
| 15 | `40090` | `TEXT` | 0 | None | 0 |
| 16 | `40093` | `TEXT` | 0 | None | 0 |
| 17 | `40800` | `BLOB` | 0 | None | 0 |
| 18 | `40900` | `BLOB` | 0 | None | 0 |
| 19 | `40105` | `INTEGER` | 0 | None | 0 |
| 20 | `40005` | `INTEGER` | 0 | None | 0 |
| 21 | `40058` | `INTEGER` | 0 | None | 0 |
| 22 | `40006` | `INTEGER` | 0 | None | 0 |
| 23 | `40100` | `INTEGER` | 0 | None | 0 |
| 24 | `40600` | `BLOB` | 0 | None | 0 |
| 25 | `40060` | `INTEGER` | 0 | None | 0 |
| 26 | `40850` | `INTEGER` | 0 | None | 0 |
| 27 | `40851` | `INTEGER` | 0 | None | 0 |
| 28 | `40601` | `BLOB` | 0 | None | 0 |
| 29 | `40801` | `BLOB` | 0 | None | 0 |
| 30 | `40605` | `BLOB` | 0 | None | 0 |
| 31 | `40030` | `INTEGER` | 0 | None | 0 |
| 32 | `40033` | `INTEGER` | 0 | None | 0 |
| 33 | `40062` | `BLOB` | 0 | None | 0 |
| 34 | `40083` | `INTEGER` | 0 | None | 0 |
| 35 | `40084` | `INTEGER` | 0 | None | 0 |
| 36 | `40008` | `INTEGER` | 0 | None | 0 |
| 37 | `40009` | `INTEGER` | 0 | None | 0 |

**索引**

- `group_msg_table_idx40027_40003_40002` unique=1 origin=c
  - cols: `40027`, `40003`, `40002`
- `group_msg_table_idx40011_40012_40027` unique=0 origin=c
  - cols: `40011`, `40012`, `40027`
- `group_msg_table_idx40027_40058` unique=0 origin=c
  - cols: `40027`, `40058`
- `group_msg_table_idx40027_40003` unique=0 origin=c
  - cols: `40027`, `40003`

- max(rowid)：`7692240085229108367`


## hidden_session_storage_table_v1 (table)

```sql
CREATE TABLE hidden_session_storage_table_v1([43001] TEXT PRIMARY KEY,[43002] BLOB)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `43001` | `TEXT` | 0 | None | 1 |
| 1 | `43002` | `BLOB` | 0 | None | 0 |

**索引**

- `hidden_session_storage_table_v1_idx43001` unique=0 origin=c
  - cols: `43001`
- `sqlite_autoindex_hidden_session_storage_table_v1_1` unique=1 origin=pk
  - cols: `43001`

- max(rowid)：`1`


## import_cur_record_table (table)

```sql
CREATE TABLE import_cur_record_table([50117] TEXT PRIMARY KEY,[50111] TEXT,[50112] INTEGER,[50113] INTEGER,[50114] INTEGER,[50115] INTEGER,[50116] INTEGER,[50119] INTEGER,[50120] INTEGER,[50121] INTEGER,[50140] INTEGER,[50152] INTEGER,[50153] INTEGER,[50154] INTEGER,[50155] INTEGER)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `50117` | `TEXT` | 0 | None | 1 |
| 1 | `50111` | `TEXT` | 0 | None | 0 |
| 2 | `50112` | `INTEGER` | 0 | None | 0 |
| 3 | `50113` | `INTEGER` | 0 | None | 0 |
| 4 | `50114` | `INTEGER` | 0 | None | 0 |
| 5 | `50115` | `INTEGER` | 0 | None | 0 |
| 6 | `50116` | `INTEGER` | 0 | None | 0 |
| 7 | `50119` | `INTEGER` | 0 | None | 0 |
| 8 | `50120` | `INTEGER` | 0 | None | 0 |
| 9 | `50121` | `INTEGER` | 0 | None | 0 |
| 10 | `50140` | `INTEGER` | 0 | None | 0 |
| 11 | `50152` | `INTEGER` | 0 | None | 0 |
| 12 | `50153` | `INTEGER` | 0 | None | 0 |
| 13 | `50154` | `INTEGER` | 0 | None | 0 |
| 14 | `50155` | `INTEGER` | 0 | None | 0 |

**索引**

- `import_cur_record_table_idx50117` unique=0 origin=c
  - cols: `50117`
- `sqlite_autoindex_import_cur_record_table_1` unique=1 origin=pk
  - cols: `50117`

- max(rowid)：`None`


## import_record_table (table)

```sql
CREATE TABLE import_record_table([50111] TEXT PRIMARY KEY,[50112] INTEGER,[50113] INTEGER,[50114] INTEGER,[50115] INTEGER,[50116] INTEGER,[50119] INTEGER,[50120] INTEGER,[50121] INTEGER,[50140] INTEGER,[50152] INTEGER,[50153] INTEGER,[50154] INTEGER,[50155] INTEGER)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `50111` | `TEXT` | 0 | None | 1 |
| 1 | `50112` | `INTEGER` | 0 | None | 0 |
| 2 | `50113` | `INTEGER` | 0 | None | 0 |
| 3 | `50114` | `INTEGER` | 0 | None | 0 |
| 4 | `50115` | `INTEGER` | 0 | None | 0 |
| 5 | `50116` | `INTEGER` | 0 | None | 0 |
| 6 | `50119` | `INTEGER` | 0 | None | 0 |
| 7 | `50120` | `INTEGER` | 0 | None | 0 |
| 8 | `50121` | `INTEGER` | 0 | None | 0 |
| 9 | `50140` | `INTEGER` | 0 | None | 0 |
| 10 | `50152` | `INTEGER` | 0 | None | 0 |
| 11 | `50153` | `INTEGER` | 0 | None | 0 |
| 12 | `50154` | `INTEGER` | 0 | None | 0 |
| 13 | `50155` | `INTEGER` | 0 | None | 0 |

**索引**

- `import_record_table_idx50114_50115` unique=0 origin=c
  - cols: `50114`, `50115`
- `import_record_table_idx50115` unique=0 origin=c
  - cols: `50115`
- `import_record_table_idx50114` unique=0 origin=c
  - cols: `50114`
- `import_record_table_idx50111` unique=0 origin=c
  - cols: `50111`
- `sqlite_autoindex_import_record_table_1` unique=1 origin=pk
  - cols: `50111`

- max(rowid)：`None`


## import_status_table (table)

```sql
CREATE TABLE import_status_table([50117] TEXT PRIMARY KEY,[50118] INTEGER,[50115] INTEGER,[50122] INTEGER,[50123] INTEGER,[50124] INTEGER,[50125] INTEGER,[50126] INTEGER,[50127] INTEGER,[50128] INTEGER,[50129] INTEGER,[50130] TEXT,[50131] INTEGER,[50132] INTEGER,[50139] INTEGER,[50141] INTEGER,[50142] INTEGER,[50143] TEXT,[50144] INTEGER,[50145] TEXT,[50146] INTEGER,[50147] INTEGER,[50148] INTEGER,[50149] INTEGER,[50150] INTEGER,[50151] INTEGER,[50133] INTEGER,[50134] INTEGER,[50135] INTEGER,[50136] INTEGER,[50137] INTEGER,[50138] INTEGER)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `50117` | `TEXT` | 0 | None | 1 |
| 1 | `50118` | `INTEGER` | 0 | None | 0 |
| 2 | `50115` | `INTEGER` | 0 | None | 0 |
| 3 | `50122` | `INTEGER` | 0 | None | 0 |
| 4 | `50123` | `INTEGER` | 0 | None | 0 |
| 5 | `50124` | `INTEGER` | 0 | None | 0 |
| 6 | `50125` | `INTEGER` | 0 | None | 0 |
| 7 | `50126` | `INTEGER` | 0 | None | 0 |
| 8 | `50127` | `INTEGER` | 0 | None | 0 |
| 9 | `50128` | `INTEGER` | 0 | None | 0 |
| 10 | `50129` | `INTEGER` | 0 | None | 0 |
| 11 | `50130` | `TEXT` | 0 | None | 0 |
| 12 | `50131` | `INTEGER` | 0 | None | 0 |
| 13 | `50132` | `INTEGER` | 0 | None | 0 |
| 14 | `50139` | `INTEGER` | 0 | None | 0 |
| 15 | `50141` | `INTEGER` | 0 | None | 0 |
| 16 | `50142` | `INTEGER` | 0 | None | 0 |
| 17 | `50143` | `TEXT` | 0 | None | 0 |
| 18 | `50144` | `INTEGER` | 0 | None | 0 |
| 19 | `50145` | `TEXT` | 0 | None | 0 |
| 20 | `50146` | `INTEGER` | 0 | None | 0 |
| 21 | `50147` | `INTEGER` | 0 | None | 0 |
| 22 | `50148` | `INTEGER` | 0 | None | 0 |
| 23 | `50149` | `INTEGER` | 0 | None | 0 |
| 24 | `50150` | `INTEGER` | 0 | None | 0 |
| 25 | `50151` | `INTEGER` | 0 | None | 0 |
| 26 | `50133` | `INTEGER` | 0 | None | 0 |
| 27 | `50134` | `INTEGER` | 0 | None | 0 |
| 28 | `50135` | `INTEGER` | 0 | None | 0 |
| 29 | `50136` | `INTEGER` | 0 | None | 0 |
| 30 | `50137` | `INTEGER` | 0 | None | 0 |
| 31 | `50138` | `INTEGER` | 0 | None | 0 |

**索引**

- `import_status_table_idx50123` unique=0 origin=c
  - cols: `50123`
- `import_status_table_idx50122` unique=0 origin=c
  - cols: `50122`
- `import_status_table_idx50115` unique=0 origin=c
  - cols: `50115`
- `import_status_table_idx50118` unique=0 origin=c
  - cols: `50118`
- `import_status_table_idx50117` unique=0 origin=c
  - cols: `50117`
- `sqlite_autoindex_import_status_table_1` unique=1 origin=pk
  - cols: `50117`

- max(rowid)：`1`


## kv_tofu_msg_table (table)

```sql
CREATE TABLE kv_tofu_msg_table([48901] TEXT PRIMARY KEY,[48902] BLOB)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `48901` | `TEXT` | 0 | None | 1 |
| 1 | `48902` | `BLOB` | 0 | None | 0 |

**索引**

- `sqlite_autoindex_kv_tofu_msg_table_1` unique=1 origin=pk
  - cols: `48901`

- max(rowid)：`22`


## msg_unread_info_table (table)

```sql
CREATE TABLE msg_unread_info_table([48901] TEXT PRIMARY KEY,[48902] BLOB)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `48901` | `TEXT` | 0 | None | 1 |
| 1 | `48902` | `BLOB` | 0 | None | 0 |

**索引**

- `sqlite_autoindex_msg_unread_info_table_1` unique=1 origin=pk
  - cols: `48901`

- max(rowid)：`434`


## nearby_pro_contact_list_table (table)

```sql
CREATE TABLE nearby_pro_contact_list_table([40021] TEXT PRIMARY KEY,[40027] INTEGER,[40094] TEXT,[40096] TEXT,[41110] TEXT)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `40021` | `TEXT` | 0 | None | 1 |
| 1 | `40027` | `INTEGER` | 0 | None | 0 |
| 2 | `40094` | `TEXT` | 0 | None | 0 |
| 3 | `40096` | `TEXT` | 0 | None | 0 |
| 4 | `41110` | `TEXT` | 0 | None | 0 |

**索引**

- `nearby_pro_contact_list_table_idx40027` unique=0 origin=c
  - cols: `40027`
- `nearby_pro_contact_list_table_idx40021` unique=0 origin=c
  - cols: `40021`
- `sqlite_autoindex_nearby_pro_contact_list_table_1` unique=1 origin=pk
  - cols: `40021`

- max(rowid)：`None`


## nt_kv_storage_table (table)

```sql
CREATE TABLE nt_kv_storage_table([48901] TEXT PRIMARY KEY,[48902] BLOB)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `48901` | `TEXT` | 0 | None | 1 |
| 1 | `48902` | `BLOB` | 0 | None | 0 |

**索引**

- `sqlite_autoindex_nt_kv_storage_table_1` unique=1 origin=pk
  - cols: `48901`

- max(rowid)：`1325`


## nt_uid_mapping_table (table)

```sql
CREATE TABLE nt_uid_mapping_table([48901] INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,[48902] TEXT,[48912] TEXT,[1002] INTEGER)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `48901` | `INTEGER` | 1 | None | 1 |
| 1 | `48902` | `TEXT` | 0 | None | 0 |
| 2 | `48912` | `TEXT` | 0 | None | 0 |
| 3 | `1002` | `INTEGER` | 0 | None | 0 |

- max(rowid)：`70`


## pai_yi_pai_msg_id_table (table)

```sql
CREATE TABLE pai_yi_pai_msg_id_table([48901] TEXT PRIMARY KEY,[48902] BLOB)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `48901` | `TEXT` | 0 | None | 1 |
| 1 | `48902` | `BLOB` | 0 | None | 0 |

**索引**

- `sqlite_autoindex_pai_yi_pai_msg_id_table_1` unique=1 origin=pk
  - cols: `48901`

- max(rowid)：`112439`


## recent_contact_delete_storage (table)

```sql
CREATE TABLE recent_contact_delete_storage([1005] TEXT PRIMARY KEY,[40050] INTEGER,[49740] INTEGER)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `1005` | `TEXT` | 0 | None | 1 |
| 1 | `40050` | `INTEGER` | 0 | None | 0 |
| 2 | `49740` | `INTEGER` | 0 | None | 0 |

**索引**

- `recent_contact_delete_storage_idx49740` unique=0 origin=c
  - cols: `49740`
- `sqlite_autoindex_recent_contact_delete_storage_1` unique=1 origin=pk
  - cols: `1005`

- max(rowid)：`24`


## recent_contact_top_table (table)

```sql
CREATE TABLE recent_contact_top_table([41145] INTEGER PRIMARY KEY,[40010] INTEGER,[41103] INTEGER,[1000] TEXT,[60001] INTEGER)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `41145` | `INTEGER` | 0 | None | 1 |
| 1 | `40010` | `INTEGER` | 0 | None | 0 |
| 2 | `41103` | `INTEGER` | 0 | None | 0 |
| 3 | `1000` | `TEXT` | 0 | None | 0 |
| 4 | `60001` | `INTEGER` | 0 | None | 0 |

**索引**

- `recent_contact_top_table_idx40010` unique=0 origin=c
  - cols: `40010`

- max(rowid)：`8488873732716650229`


## recent_contact_v3_table (table)

```sql
CREATE TABLE recent_contact_v3_table([40055] INTEGER,[40010] INTEGER,[40027] INTEGER,[40021] TEXT,[40030] INTEGER,[40051] BLOB,[40041] INTEGER,[41102] INTEGER PRIMARY KEY,[40056] TEXT,[40050] INTEGER,[40003] INTEGER,[40094] TEXT,[40093] TEXT,[40090] TEXT,[40095] TEXT,[40096] TEXT,[40001] INTEGER,[41103] INTEGER,[41104] INTEGER,[40020] TEXT,[40033] INTEGER,[41220] INTEGER,[40600] BLOB,[41106] INTEGER,[41107] INTEGER,[41108] INTEGER,[41110] TEXT,[40011] INTEGER,[41114] INTEGER,[41115] BLOB,[41116] BLOB,[42261] INTEGER,[41124] INTEGER,[41123] INTEGER,[41130] INTEGER,[41136] INTEGER,[41131] BLOB,[40022] TEXT,[41127] TEXT,[40092] TEXT,[40091] TEXT,[40014] INTEGER,[41126] INTEGER,[41128] BLOB,[41133] INTEGER,[41134] INTEGER,[41135] TEXT,[49102] INTEGER,[49103] INTEGER,[41132] INTEGER,[41138] INTEGER,[41137] INTEGER,[41144] INTEGER,[41147] INTEGER,[41146] INTEGER,[41148] TEXT,[60001] INTEGER,[41150] BLOB,[40005] INTEGER,[40002] INTEGER,[40006] INTEGER,[41158] INTEGER,[41159] INTEGER)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `40055` | `INTEGER` | 0 | None | 0 |
| 1 | `40010` | `INTEGER` | 0 | None | 0 |
| 2 | `40027` | `INTEGER` | 0 | None | 0 |
| 3 | `40021` | `TEXT` | 0 | None | 0 |
| 4 | `40030` | `INTEGER` | 0 | None | 0 |
| 5 | `40051` | `BLOB` | 0 | None | 0 |
| 6 | `40041` | `INTEGER` | 0 | None | 0 |
| 7 | `41102` | `INTEGER` | 0 | None | 1 |
| 8 | `40056` | `TEXT` | 0 | None | 0 |
| 9 | `40050` | `INTEGER` | 0 | None | 0 |
| 10 | `40003` | `INTEGER` | 0 | None | 0 |
| 11 | `40094` | `TEXT` | 0 | None | 0 |
| 12 | `40093` | `TEXT` | 0 | None | 0 |
| 13 | `40090` | `TEXT` | 0 | None | 0 |
| 14 | `40095` | `TEXT` | 0 | None | 0 |
| 15 | `40096` | `TEXT` | 0 | None | 0 |
| 16 | `40001` | `INTEGER` | 0 | None | 0 |
| 17 | `41103` | `INTEGER` | 0 | None | 0 |
| 18 | `41104` | `INTEGER` | 0 | None | 0 |
| 19 | `40020` | `TEXT` | 0 | None | 0 |
| 20 | `40033` | `INTEGER` | 0 | None | 0 |
| 21 | `41220` | `INTEGER` | 0 | None | 0 |
| 22 | `40600` | `BLOB` | 0 | None | 0 |
| 23 | `41106` | `INTEGER` | 0 | None | 0 |
| 24 | `41107` | `INTEGER` | 0 | None | 0 |
| 25 | `41108` | `INTEGER` | 0 | None | 0 |
| 26 | `41110` | `TEXT` | 0 | None | 0 |
| 27 | `40011` | `INTEGER` | 0 | None | 0 |
| 28 | `41114` | `INTEGER` | 0 | None | 0 |
| 29 | `41115` | `BLOB` | 0 | None | 0 |
| 30 | `41116` | `BLOB` | 0 | None | 0 |
| 31 | `42261` | `INTEGER` | 0 | None | 0 |
| 32 | `41124` | `INTEGER` | 0 | None | 0 |
| 33 | `41123` | `INTEGER` | 0 | None | 0 |
| 34 | `41130` | `INTEGER` | 0 | None | 0 |
| 35 | `41136` | `INTEGER` | 0 | None | 0 |
| 36 | `41131` | `BLOB` | 0 | None | 0 |
| 37 | `40022` | `TEXT` | 0 | None | 0 |
| 38 | `41127` | `TEXT` | 0 | None | 0 |
| 39 | `40092` | `TEXT` | 0 | None | 0 |
| 40 | `40091` | `TEXT` | 0 | None | 0 |
| 41 | `40014` | `INTEGER` | 0 | None | 0 |
| 42 | `41126` | `INTEGER` | 0 | None | 0 |
| 43 | `41128` | `BLOB` | 0 | None | 0 |
| 44 | `41133` | `INTEGER` | 0 | None | 0 |
| 45 | `41134` | `INTEGER` | 0 | None | 0 |
| 46 | `41135` | `TEXT` | 0 | None | 0 |
| 47 | `49102` | `INTEGER` | 0 | None | 0 |
| 48 | `49103` | `INTEGER` | 0 | None | 0 |
| 49 | `41132` | `INTEGER` | 0 | None | 0 |
| 50 | `41138` | `INTEGER` | 0 | None | 0 |
| 51 | `41137` | `INTEGER` | 0 | None | 0 |
| 52 | `41144` | `INTEGER` | 0 | None | 0 |
| 53 | `41147` | `INTEGER` | 0 | None | 0 |
| 54 | `41146` | `INTEGER` | 0 | None | 0 |
| 55 | `41148` | `TEXT` | 0 | None | 0 |
| 56 | `60001` | `INTEGER` | 0 | None | 0 |
| 57 | `41150` | `BLOB` | 0 | None | 0 |
| 58 | `40005` | `INTEGER` | 0 | None | 0 |
| 59 | `40002` | `INTEGER` | 0 | None | 0 |
| 60 | `40006` | `INTEGER` | 0 | None | 0 |
| 61 | `41158` | `INTEGER` | 0 | None | 0 |
| 62 | `41159` | `INTEGER` | 0 | None | 0 |

**索引**

- `recent_contact_v3_table_idx40055_40021` unique=1 origin=c
  - cols: `40055`, `40021`
- `recent_contact_v3_table_idx40010_40027` unique=0 origin=c
  - cols: `40010`, `40027`
- `recent_contact_v3_table_idx41136` unique=0 origin=c
  - cols: `41136`
- `recent_contact_v3_table_idx40011` unique=0 origin=c
  - cols: `40011`
- `recent_contact_v3_table_idx40021` unique=0 origin=c
  - cols: `40021`
- `recent_contact_v3_table_idx40027` unique=0 origin=c
  - cols: `40027`
- `recent_contact_v3_table_idx40010` unique=0 origin=c
  - cols: `40010`

- max(rowid)：`7607494192766743490`


## search_history (table)

```sql
CREATE TABLE search_history([100210] INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,[100211] BLOB)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `100210` | `INTEGER` | 1 | None | 1 |
| 1 | `100211` | `BLOB` | 0 | None | 0 |

- max(rowid)：`83`


## service_assistant_contact (table)

```sql
CREATE TABLE service_assistant_contact([41102] INTEGER PRIMARY KEY,[40051] BLOB,[40050] INTEGER,[41110] TEXT,[40094] TEXT,[41131] BLOB,[40001] INTEGER)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `41102` | `INTEGER` | 0 | None | 1 |
| 1 | `40051` | `BLOB` | 0 | None | 0 |
| 2 | `40050` | `INTEGER` | 0 | None | 0 |
| 3 | `41110` | `TEXT` | 0 | None | 0 |
| 4 | `40094` | `TEXT` | 0 | None | 0 |
| 5 | `41131` | `BLOB` | 0 | None | 0 |
| 6 | `40001` | `INTEGER` | 0 | None | 0 |

- max(rowid)：`102761677`


## service_assistant_msg_table (table)

```sql
CREATE TABLE service_assistant_msg_table([40001] INTEGER PRIMARY KEY,[40002] INTEGER,[40003] INTEGER,[40010] INTEGER,[40011] INTEGER,[40012] INTEGER,[40013] INTEGER,[40020] TEXT,[40026] INTEGER,[40021] TEXT,[40027] INTEGER,[40035] INTEGER,[40040] INTEGER,[40041] INTEGER,[40050] INTEGER,[40052] INTEGER,[40090] TEXT,[40093] TEXT,[40800] BLOB,[40900] BLOB,[40105] INTEGER,[40005] INTEGER,[40058] INTEGER,[40006] INTEGER,[40100] INTEGER,[40600] BLOB,[40060] INTEGER,[40850] INTEGER,[40851] INTEGER,[40601] BLOB,[40801] BLOB,[40605] BLOB,[40030] INTEGER,[40033] INTEGER)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `40001` | `INTEGER` | 0 | None | 1 |
| 1 | `40002` | `INTEGER` | 0 | None | 0 |
| 2 | `40003` | `INTEGER` | 0 | None | 0 |
| 3 | `40010` | `INTEGER` | 0 | None | 0 |
| 4 | `40011` | `INTEGER` | 0 | None | 0 |
| 5 | `40012` | `INTEGER` | 0 | None | 0 |
| 6 | `40013` | `INTEGER` | 0 | None | 0 |
| 7 | `40020` | `TEXT` | 0 | None | 0 |
| 8 | `40026` | `INTEGER` | 0 | None | 0 |
| 9 | `40021` | `TEXT` | 0 | None | 0 |
| 10 | `40027` | `INTEGER` | 0 | None | 0 |
| 11 | `40035` | `INTEGER` | 0 | None | 0 |
| 12 | `40040` | `INTEGER` | 0 | None | 0 |
| 13 | `40041` | `INTEGER` | 0 | None | 0 |
| 14 | `40050` | `INTEGER` | 0 | None | 0 |
| 15 | `40052` | `INTEGER` | 0 | None | 0 |
| 16 | `40090` | `TEXT` | 0 | None | 0 |
| 17 | `40093` | `TEXT` | 0 | None | 0 |
| 18 | `40800` | `BLOB` | 0 | None | 0 |
| 19 | `40900` | `BLOB` | 0 | None | 0 |
| 20 | `40105` | `INTEGER` | 0 | None | 0 |
| 21 | `40005` | `INTEGER` | 0 | None | 0 |
| 22 | `40058` | `INTEGER` | 0 | None | 0 |
| 23 | `40006` | `INTEGER` | 0 | None | 0 |
| 24 | `40100` | `INTEGER` | 0 | None | 0 |
| 25 | `40600` | `BLOB` | 0 | None | 0 |
| 26 | `40060` | `INTEGER` | 0 | None | 0 |
| 27 | `40850` | `INTEGER` | 0 | None | 0 |
| 28 | `40851` | `INTEGER` | 0 | None | 0 |
| 29 | `40601` | `BLOB` | 0 | None | 0 |
| 30 | `40801` | `BLOB` | 0 | None | 0 |
| 31 | `40605` | `BLOB` | 0 | None | 0 |
| 32 | `40030` | `INTEGER` | 0 | None | 0 |
| 33 | `40033` | `INTEGER` | 0 | None | 0 |

**索引**

- `service_assistant_msg_table_idx40035_40002_40005` unique=1 origin=c
  - cols: `40035`, `40002`, `40005`
- `service_assistant_msg_table_idx40011_40050_40001` unique=0 origin=c
  - cols: `40011`, `40050`, `40001`
- `service_assistant_msg_table_idx40035_40058` unique=0 origin=c
  - cols: `40035`, `40058`
- `service_assistant_msg_table_idx40035_40050` unique=0 origin=c
  - cols: `40035`, `40050`
- `service_assistant_msg_table_idx40035_40003` unique=0 origin=c
  - cols: `40035`, `40003`

- max(rowid)：`7616688397487984306`


## them_module_storage_table_v1 (table)

```sql
CREATE TABLE them_module_storage_table_v1([43001] TEXT PRIMARY KEY,[43002] BLOB)
```

**列**

| cid | name | type | notnull | dflt | pk |
|---:|---|---|---:|---|---:|
| 0 | `43001` | `TEXT` | 0 | None | 1 |
| 1 | `43002` | `BLOB` | 0 | None | 0 |

**索引**

- `them_module_storage_table_v1_idx43001` unique=0 origin=c
  - cols: `43001`
- `sqlite_autoindex_them_module_storage_table_v1_1` unique=1 origin=pk
  - cols: `43001`

- max(rowid)：`1`

