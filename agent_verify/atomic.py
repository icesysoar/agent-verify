"""原子文件写入 v2 —— 参考 Hermes utils.py atomic_replace 设计。

v2 新增（Hermes 吸收）:
  - 文件权限保留: os.replace 后恢复原文件 mode
  - 跨设备 fallback: EXDEV 时使用复制+同步+删除
  - 符号链接感知: realpath 解析后再替换

每次写文件用 mkstemp + os.replace，确保:
1. 写入中崩溃 → 旧文件完整保留
2. 不会出现半写（partial-write）文件
3. 文件权限不丢失（Docker 部署安全）
4. 跨平台兼容（Windows/Linux/macOS）
"""

import os
import shutil
import stat
import tempfile


def _preserve_metadata(src: str, dst: str):
    """保留文件元数据：权限、属主（参考 Hermes _preserve_file_mode/_owner）。

    在 os.replace 之后调用，恢复原始文件的 mode。
    Windows 上属主保留不可用，仅保留 mode。
    """
    try:
        st = os.stat(src)
        # 保留文件权限
        os.chmod(dst, stat.S_IMODE(st.st_mode))
    except OSError:
        pass  # 权限保留失败不影响主流程


def atomic_write(path: str, content: str, mode: str = "w", encoding: str = "utf-8",
                 preserve_metadata: bool = True):
    """原子写入文件——先写临时文件，成功后再原子替换旧文件。

    v2: 增强权限保留 + 跨设备 fallback。

    Args:
        path: 目标文件路径
        content: 写入内容
        mode: 写入模式 ('w' 或 'wb')
        encoding: 文本编码
        preserve_metadata: 是否保留原文件权限
    """
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)

    # 解析符号链接（参考 Hermes realpath）
    real_path = os.path.realpath(path) if os.path.exists(path) else path

    # 保存原始文件元数据
    orig_stat = None
    if preserve_metadata and os.path.isfile(real_path):
        try:
            orig_stat = os.stat(real_path)
        except OSError:
            pass

    fd, tmp = tempfile.mkstemp(dir=d, prefix=".atomic_")
    try:
        with os.fdopen(fd, mode, encoding=encoding if 'b' not in mode else None) as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())  # 强制落盘

        try:
            os.replace(tmp, real_path)  # 原子替换
        except OSError as e:
            if getattr(e, 'errno', 0) in (18,):  # EXDEV: 跨设备
                # Fallback: 复制 + 同步 + 删除（参考 Hermes atomic_replace）
                shutil.copy2(tmp, real_path)
                os.unlink(tmp)
            else:
                raise

        # 恢复文件权限
        if orig_stat is not None and preserve_metadata:
            try:
                os.chmod(real_path, stat.S_IMODE(orig_stat.st_mode))
            except OSError:
                pass

    except Exception:
        if os.path.isfile(tmp):
            os.unlink(tmp)
        raise


def atomic_json(path: str, data, preserve_metadata: bool = True, **kwargs):
    """原子写入 JSON 文件。"""
    import json
    content = json.dumps(data, ensure_ascii=False,
                         indent=kwargs.pop("indent", 2), **kwargs)
    atomic_write(path, content, preserve_metadata=preserve_metadata)


def safe_load_json(path: str, default=None) -> dict:
    """安全读取 JSON——文件不存在或损坏时不抛异常。"""
    import json
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return default if default is not None else {}
