/*
 * ntqqvfs - SQLite 扩展入口包装（用于 sqlcipher CLI / Python 调试）
 *
 * 背景：
 * - Android App 侧通过 JNI 调用 `ntqqvfs_register(NULL, 1)` 安装自定义 VFS。
 * - sqlite3/sqlcipher CLI 的 `.load` 需要一个符合扩展 ABI 的入口：
 *     int sqlite3_extension_init(sqlite3*, char**, const sqlite3_api_routines*)
 *
 * 本文件提供该入口，并在加载时把 ntqqvfs 注册为默认 VFS（makeDefault=1）。
 *
 * 注意：
 * - 这里不引入 sqlite3.h，避免额外头文件依赖；只声明最小的类型占位。
 * - 该 so 需要与提供 sqlite3 符号的进程（sqlcipher/SQLite）在同一进程中加载。
 */

#include <stddef.h>

typedef struct sqlite3 sqlite3;
typedef struct sqlite3_api_routines sqlite3_api_routines;

// 由 app/src/main/cpp/ntqqvfs.c 提供
extern int ntqqvfs_register(const char *baseVfsName, int makeDefault);

__attribute__((visibility("default"))) int sqlite3_extension_init(
    sqlite3 *db,
    char **pzErrMsg,
    const sqlite3_api_routines *pApi
) {
  (void)db;
  (void)pzErrMsg;
  (void)pApi;
  return ntqqvfs_register(NULL, 1 /* makeDefault */);
}

// 兼容：允许 `.load lib entry` 指定该入口名
__attribute__((visibility("default"))) int sqlite3_ntqqvfs_init(
    sqlite3 *db,
    char **pzErrMsg,
    const sqlite3_api_routines *pApi
) {
  return sqlite3_extension_init(db, pzErrMsg, pApi);
}

