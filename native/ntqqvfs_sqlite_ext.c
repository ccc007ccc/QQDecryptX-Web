/*
 * ntqqvfs - SQLite/SQLCipher CLI 扩展版本（Termux / Python 调试用）
 *
 * 目标：
 * - 让带“前置自定义头”（常见 1024 bytes）的 NTQQ `nt_msg.db` 可以被 SQLCipher 当作
 *   “已剥离头部”的数据库原地只读打开。
 *
 * 关键差异（相比 app/src/main/cpp/ntqqvfs.c）：
 * - 这里使用 sqlite3ext.h 的 `sqlite3_api_routines`（扩展 ABI），确保注册到 **同一份**
 *   sqlite3 实例（解决 CLI 可执行文件未导出 sqlite3_vfs_* 符号导致 dlsym 失败的问题）。
 *
 * 启用条件（对齐 Android 侧）：
 * - open flags 含 SQLITE_OPEN_MAIN_DB
 * - 文件头前 16 bytes == "SQLite header 3\0"
 * - 前 256 bytes 内包含 "QQ_NT DB"
 *
 * 行为：
 * - 仅对 MAIN_DB 做 offset（prefix）变换：xRead/xWrite/xTruncate/xFileSize/xFetch/xUnfetch
 * - WAL/SHM/其他文件一律 offset=0（依赖 flags 过滤）
 */

#include <sqlite3ext.h>
SQLITE_EXTENSION_INIT1

#include <limits.h>
#include <stdint.h>
#include <string.h>

static const unsigned char kNtHeaderMagic[16] = {
    'S', 'Q', 'L', 'i', 't', 'e', ' ', 'h', 'e', 'a', 'd', 'e', 'r', ' ', '3', 0x00,
};
static const unsigned char kNtMarker[] = {'Q', 'Q', '_', 'N', 'T', ' ', 'D', 'B'};

static const sqlite3_int64 kDefaultPrefixBytes = 1024;

static int bytes_contains(const unsigned char *hay, int hayLen, const unsigned char *needle, int needleLen) {
  if (needleLen <= 0) return 1;
  if (hayLen < needleLen) return 0;
  const int last = hayLen - needleLen;
  for (int i = 0; i <= last; i++) {
    int ok = 1;
    for (int j = 0; j < needleLen; j++) {
      if (hay[i + j] != needle[j]) {
        ok = 0;
        break;
      }
    }
    if (ok) return 1;
  }
  return 0;
}

static sqlite3_int64 parse_prefix_from_header(const unsigned char *hdr256) {
  // NTQQ 伪 SQLite header 通常复用 bytes[16..17] 作为“头部长度”提示（大端 uint16）。
  int hi = (int)hdr256[16] & 0xFF;
  int lo = (int)hdr256[17] & 0xFF;
  int pageSize = (hi << 8) | lo;
  if (pageSize == 1) pageSize = 65536;
  if (pageSize < 512 || pageSize > 65536) return kDefaultPrefixBytes;
  if ((pageSize % 512) != 0) return kDefaultPrefixBytes;
  return (sqlite3_int64)pageSize;
}

// --- 文件包装（sqlite3_file） ---
typedef struct NtqqFile {
  sqlite3_file base;                    // 必须是首字段
  sqlite3_file *pReal;                  // 指向底层 VFS 的文件对象
  const sqlite3_io_methods *pRealMeth;  // 底层文件方法表
  sqlite3_io_methods meth;              // 我们的包装方法表（在 open 时拷贝+覆写）
  sqlite3_int64 prefix;                 // 头部偏移（启用时 >0）
  int enableOffset;                     // 0/1
} NtqqFile;

static sqlite3_int64 apply_offset(const NtqqFile *f, sqlite3_int64 ofst, int *pErr) {
  if (!f->enableOffset) return ofst;
  if (ofst < 0) {
    if (pErr) *pErr = 1;
    return ofst;
  }
  if (ofst > (INT64_MAX - f->prefix)) {
    if (pErr) *pErr = 1;
    return ofst;
  }
  return ofst + f->prefix;
}

static int ntqq_xClose(sqlite3_file *pFile) {
  NtqqFile *f = (NtqqFile *)pFile;
  return f->pRealMeth->xClose(f->pReal);
}

static int ntqq_xRead(sqlite3_file *pFile, void *zBuf, int iAmt, sqlite3_int64 iOfst) {
  NtqqFile *f = (NtqqFile *)pFile;
  int err = 0;
  sqlite3_int64 ofst = apply_offset(f, iOfst, &err);
  if (err) return SQLITE_IOERR;
  return f->pRealMeth->xRead(f->pReal, zBuf, iAmt, ofst);
}

static int ntqq_xWrite(sqlite3_file *pFile, const void *zBuf, int iAmt, sqlite3_int64 iOfst) {
  NtqqFile *f = (NtqqFile *)pFile;
  int err = 0;
  sqlite3_int64 ofst = apply_offset(f, iOfst, &err);
  if (err) return SQLITE_IOERR;
  return f->pRealMeth->xWrite(f->pReal, zBuf, iAmt, ofst);
}

static int ntqq_xTruncate(sqlite3_file *pFile, sqlite3_int64 size) {
  NtqqFile *f = (NtqqFile *)pFile;
  if (!f->enableOffset) return f->pRealMeth->xTruncate(f->pReal, size);
  if (size < 0) return SQLITE_IOERR;
  if (size > (INT64_MAX - f->prefix)) return SQLITE_IOERR;
  return f->pRealMeth->xTruncate(f->pReal, size + f->prefix);
}

static int ntqq_xSync(sqlite3_file *pFile, int flags) {
  NtqqFile *f = (NtqqFile *)pFile;
  return f->pRealMeth->xSync(f->pReal, flags);
}

static int ntqq_xFileSize(sqlite3_file *pFile, sqlite3_int64 *pSize) {
  NtqqFile *f = (NtqqFile *)pFile;
  sqlite3_int64 raw = 0;
  int rc = f->pRealMeth->xFileSize(f->pReal, &raw);
  if (rc != SQLITE_OK) return rc;
  if (!f->enableOffset) {
    *pSize = raw;
    return SQLITE_OK;
  }
  *pSize = (raw > f->prefix) ? (raw - f->prefix) : 0;
  return SQLITE_OK;
}

static int ntqq_xLock(sqlite3_file *pFile, int eLock) {
  NtqqFile *f = (NtqqFile *)pFile;
  return f->pRealMeth->xLock(f->pReal, eLock);
}

static int ntqq_xUnlock(sqlite3_file *pFile, int eLock) {
  NtqqFile *f = (NtqqFile *)pFile;
  return f->pRealMeth->xUnlock(f->pReal, eLock);
}

static int ntqq_xCheckReservedLock(sqlite3_file *pFile, int *pResOut) {
  NtqqFile *f = (NtqqFile *)pFile;
  return f->pRealMeth->xCheckReservedLock(f->pReal, pResOut);
}

static int ntqq_xFileControl(sqlite3_file *pFile, int op, void *pArg) {
  NtqqFile *f = (NtqqFile *)pFile;
  return f->pRealMeth->xFileControl(f->pReal, op, pArg);
}

static int ntqq_xSectorSize(sqlite3_file *pFile) {
  NtqqFile *f = (NtqqFile *)pFile;
  return f->pRealMeth->xSectorSize(f->pReal);
}

static int ntqq_xDeviceCharacteristics(sqlite3_file *pFile) {
  NtqqFile *f = (NtqqFile *)pFile;
  return f->pRealMeth->xDeviceCharacteristics(f->pReal);
}

static int ntqq_xShmMap(sqlite3_file *pFile, int iPg, int pgsz, int isWrite, void volatile **pp) {
  NtqqFile *f = (NtqqFile *)pFile;
  if (f->pRealMeth->iVersion < 2 || f->pRealMeth->xShmMap == 0) return SQLITE_ERROR;
  return f->pRealMeth->xShmMap(f->pReal, iPg, pgsz, isWrite, pp);
}

static int ntqq_xShmLock(sqlite3_file *pFile, int offset, int n, int flags) {
  NtqqFile *f = (NtqqFile *)pFile;
  if (f->pRealMeth->iVersion < 2 || f->pRealMeth->xShmLock == 0) return SQLITE_ERROR;
  return f->pRealMeth->xShmLock(f->pReal, offset, n, flags);
}

static void ntqq_xShmBarrier(sqlite3_file *pFile) {
  NtqqFile *f = (NtqqFile *)pFile;
  if (f->pRealMeth->iVersion < 2 || f->pRealMeth->xShmBarrier == 0) return;
  f->pRealMeth->xShmBarrier(f->pReal);
}

static int ntqq_xShmUnmap(sqlite3_file *pFile, int deleteFlag) {
  NtqqFile *f = (NtqqFile *)pFile;
  if (f->pRealMeth->iVersion < 2 || f->pRealMeth->xShmUnmap == 0) return SQLITE_ERROR;
  return f->pRealMeth->xShmUnmap(f->pReal, deleteFlag);
}

static int ntqq_xFetch(sqlite3_file *pFile, sqlite3_int64 iOfst, int iAmt, void **pp) {
  NtqqFile *f = (NtqqFile *)pFile;
  if (pp) *pp = 0;
  if (f->pRealMeth->iVersion < 3 || f->pRealMeth->xFetch == 0) {
    // 返回 OK 且 *pp=NULL：让 SQLite 自动回退到 xRead 路径。
    return SQLITE_OK;
  }
  int err = 0;
  sqlite3_int64 ofst = apply_offset(f, iOfst, &err);
  if (err) return SQLITE_IOERR;
  return f->pRealMeth->xFetch(f->pReal, ofst, iAmt, pp);
}

static int ntqq_xUnfetch(sqlite3_file *pFile, sqlite3_int64 iOfst, void *p) {
  NtqqFile *f = (NtqqFile *)pFile;
  if (f->pRealMeth->iVersion < 3 || f->pRealMeth->xUnfetch == 0) return SQLITE_OK;
  int err = 0;
  sqlite3_int64 ofst = apply_offset(f, iOfst, &err);
  if (err) return SQLITE_IOERR;
  return f->pRealMeth->xUnfetch(f->pReal, ofst, p);
}

// --- VFS 包装（sqlite3_vfs） ---
static sqlite3_vfs gVfs;
static int gRealFileOffset = 0;

static sqlite3_vfs *real_vfs(sqlite3_vfs *pVfs) { return (sqlite3_vfs *)pVfs->pAppData; }

static int ntqq_vfs_xDelete(sqlite3_vfs *pVfs, const char *zName, int syncDir) {
  sqlite3_vfs *r = real_vfs(pVfs);
  return r->xDelete(r, zName, syncDir);
}

static int ntqq_vfs_xAccess(sqlite3_vfs *pVfs, const char *zName, int flags, int *pResOut) {
  sqlite3_vfs *r = real_vfs(pVfs);
  return r->xAccess(r, zName, flags, pResOut);
}

static int ntqq_vfs_xFullPathname(sqlite3_vfs *pVfs, const char *zName, int nOut, char *zOut) {
  sqlite3_vfs *r = real_vfs(pVfs);
  return r->xFullPathname(r, zName, nOut, zOut);
}

static void *ntqq_vfs_xDlOpen(sqlite3_vfs *pVfs, const char *zFilename) {
  sqlite3_vfs *r = real_vfs(pVfs);
  return r->xDlOpen(r, zFilename);
}

static void ntqq_vfs_xDlError(sqlite3_vfs *pVfs, int nByte, char *zErrMsg) {
  sqlite3_vfs *r = real_vfs(pVfs);
  r->xDlError(r, nByte, zErrMsg);
}

static void (*ntqq_vfs_xDlSym(sqlite3_vfs *pVfs, void *pH, const char *zSym))(void) {
  sqlite3_vfs *r = real_vfs(pVfs);
  return r->xDlSym(r, pH, zSym);
}

static void ntqq_vfs_xDlClose(sqlite3_vfs *pVfs, void *pH) {
  sqlite3_vfs *r = real_vfs(pVfs);
  r->xDlClose(r, pH);
}

static int ntqq_vfs_xRandomness(sqlite3_vfs *pVfs, int nByte, char *zOut) {
  sqlite3_vfs *r = real_vfs(pVfs);
  return r->xRandomness(r, nByte, zOut);
}

static int ntqq_vfs_xSleep(sqlite3_vfs *pVfs, int microseconds) {
  sqlite3_vfs *r = real_vfs(pVfs);
  return r->xSleep(r, microseconds);
}

static int ntqq_vfs_xCurrentTime(sqlite3_vfs *pVfs, double *pTime) {
  sqlite3_vfs *r = real_vfs(pVfs);
  return r->xCurrentTime(r, pTime);
}

static int ntqq_vfs_xGetLastError(sqlite3_vfs *pVfs, int a, char *b) {
  sqlite3_vfs *r = real_vfs(pVfs);
  return r->xGetLastError ? r->xGetLastError(r, a, b) : SQLITE_OK;
}

static int ntqq_vfs_xCurrentTimeInt64(sqlite3_vfs *pVfs, sqlite3_int64 *pTime) {
  sqlite3_vfs *r = real_vfs(pVfs);
  if (r->iVersion >= 2 && r->xCurrentTimeInt64) {
    return r->xCurrentTimeInt64(r, pTime);
  }
  // fallback: xCurrentTime(double julianDay) -> int64 julianDay * 86400000
  double t = 0.0;
  int rc = r->xCurrentTime(r, &t);
  if (rc != SQLITE_OK) return rc;
  *pTime = (sqlite3_int64)(t * 86400000.0);
  return SQLITE_OK;
}

static int ntqq_vfs_xSetSystemCall(sqlite3_vfs *pVfs, const char *zName, sqlite3_syscall_ptr pCall) {
  sqlite3_vfs *r = real_vfs(pVfs);
  if (r->iVersion < 3 || r->xSetSystemCall == 0) return SQLITE_NOTFOUND;
  return r->xSetSystemCall(r, zName, pCall);
}

static sqlite3_syscall_ptr ntqq_vfs_xGetSystemCall(sqlite3_vfs *pVfs, const char *zName) {
  sqlite3_vfs *r = real_vfs(pVfs);
  if (r->iVersion < 3 || r->xGetSystemCall == 0) return (sqlite3_syscall_ptr)0;
  return r->xGetSystemCall(r, zName);
}

static const char *ntqq_vfs_xNextSystemCall(sqlite3_vfs *pVfs, const char *zName) {
  sqlite3_vfs *r = real_vfs(pVfs);
  if (r->iVersion < 3 || r->xNextSystemCall == 0) return (const char *)0;
  return r->xNextSystemCall(r, zName);
}

static int ntqq_vfs_xOpen(sqlite3_vfs *pVfs, const char *zName, sqlite3_file *pFile, int flags, int *pOutFlags) {
  sqlite3_vfs *r = real_vfs(pVfs);
  NtqqFile *f = (NtqqFile *)pFile;
  memset(f, 0, sizeof(*f));

  sqlite3_file *realFile = (sqlite3_file *)(((unsigned char *)pFile) + gRealFileOffset);
  f->pReal = realFile;

  int rc = r->xOpen(r, zName, realFile, flags, pOutFlags);
  if (rc != SQLITE_OK) return rc;

  f->pRealMeth = realFile->pMethods;
  if (f->pRealMeth == 0) return SQLITE_ERROR;

  // 默认：不启用偏移；仅命中 NTQQ 头部特征才启用
  f->enableOffset = 0;
  f->prefix = 0;

  if ((flags & SQLITE_OPEN_MAIN_DB) && zName != 0) {
    unsigned char hdr[256];
    memset(hdr, 0, sizeof(hdr));
    int hrc = f->pRealMeth->xRead(realFile, hdr, (int)sizeof(hdr), 0);
    if (hrc == SQLITE_OK || hrc == SQLITE_IOERR_SHORT_READ) {
      const int magicOk = (memcmp(hdr, kNtHeaderMagic, sizeof(kNtHeaderMagic)) == 0);
      const int markerOk = bytes_contains(hdr, (int)sizeof(hdr), kNtMarker, (int)sizeof(kNtMarker));
      if (magicOk && markerOk) {
        sqlite3_int64 prefix = parse_prefix_from_header(hdr);
        sqlite3_int64 rawSize = 0;
        int src = f->pRealMeth->xFileSize(realFile, &rawSize);
        if (src == SQLITE_OK && rawSize > prefix) {
          f->enableOffset = 1;
          f->prefix = prefix;
        }
      }
    }
  }

  // 构建包装 methods：拷贝底层方法表，再覆写少数方法
  f->meth = *(f->pRealMeth);
  f->meth.xClose = ntqq_xClose;
  f->meth.xRead = ntqq_xRead;
  f->meth.xWrite = ntqq_xWrite;
  f->meth.xTruncate = ntqq_xTruncate;
  f->meth.xSync = ntqq_xSync;
  f->meth.xFileSize = ntqq_xFileSize;
  f->meth.xLock = ntqq_xLock;
  f->meth.xUnlock = ntqq_xUnlock;
  f->meth.xCheckReservedLock = ntqq_xCheckReservedLock;
  f->meth.xFileControl = ntqq_xFileControl;
  f->meth.xSectorSize = ntqq_xSectorSize;
  f->meth.xDeviceCharacteristics = ntqq_xDeviceCharacteristics;

  if (f->meth.iVersion >= 2) {
    f->meth.xShmMap = ntqq_xShmMap;
    f->meth.xShmLock = ntqq_xShmLock;
    f->meth.xShmBarrier = ntqq_xShmBarrier;
    f->meth.xShmUnmap = ntqq_xShmUnmap;
  }
  if (f->meth.iVersion >= 3) {
    f->meth.xFetch = ntqq_xFetch;
    f->meth.xUnfetch = ntqq_xUnfetch;
  }

  f->base.pMethods = &f->meth;
  return SQLITE_OK;
}

static int ntqqvfs_register(const char *baseVfsName, int makeDefault) {
  sqlite3_vfs *r = sqlite3_vfs_find(baseVfsName);
  if (r == 0) return SQLITE_ERROR;

  // 对齐 real sqlite3_file 的起始位置（避免底层 VFS 对齐要求导致未对齐访问）
  const int align = (int)sizeof(void *);
  int off = (int)sizeof(NtqqFile);
  off = (off + (align - 1)) & ~(align - 1);
  gRealFileOffset = off;

  memset(&gVfs, 0, sizeof(gVfs));
  gVfs.iVersion = r->iVersion;
  gVfs.szOsFile = gRealFileOffset + r->szOsFile;
  gVfs.mxPathname = r->mxPathname;
  gVfs.zName = "ntqqvfs";
  gVfs.pAppData = r;
  gVfs.xOpen = ntqq_vfs_xOpen;
  gVfs.xDelete = ntqq_vfs_xDelete;
  gVfs.xAccess = ntqq_vfs_xAccess;
  gVfs.xFullPathname = ntqq_vfs_xFullPathname;
  gVfs.xDlOpen = ntqq_vfs_xDlOpen;
  gVfs.xDlError = ntqq_vfs_xDlError;
  gVfs.xDlSym = ntqq_vfs_xDlSym;
  gVfs.xDlClose = ntqq_vfs_xDlClose;
  gVfs.xRandomness = ntqq_vfs_xRandomness;
  gVfs.xSleep = ntqq_vfs_xSleep;
  gVfs.xCurrentTime = ntqq_vfs_xCurrentTime;
  gVfs.xGetLastError = ntqq_vfs_xGetLastError;

  if (gVfs.iVersion >= 2) {
    gVfs.xCurrentTimeInt64 = ntqq_vfs_xCurrentTimeInt64;
  }
  if (gVfs.iVersion >= 3) {
    gVfs.xSetSystemCall = ntqq_vfs_xSetSystemCall;
    gVfs.xGetSystemCall = ntqq_vfs_xGetSystemCall;
    gVfs.xNextSystemCall = ntqq_vfs_xNextSystemCall;
  }

  return sqlite3_vfs_register(&gVfs, makeDefault ? 1 : 0);
}

__attribute__((visibility("default"))) int sqlite3_extension_init(
    sqlite3 *db,
    char **pzErrMsg,
    const sqlite3_api_routines *pApi
) {
  (void)db;
  (void)pzErrMsg;
  SQLITE_EXTENSION_INIT2(pApi);
  return ntqqvfs_register(NULL, 1 /* makeDefault */);
}

