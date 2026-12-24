# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Check the last build or export before reading an artifact in a paired adapter."""


def require_current(status, record, log):
    # Standalone tools can run without linking a project. Once linked, the
    # latest result still applies when sync was skipped on an unchanged input.
    if status is None or status.get("ok", status.get("rc") == 0):
        return
    details = status.get("tail") or status.get("err_tail") or status.get("err") or ""
    if isinstance(details, list):
        details = "\n".join(map(str, details))
    message = f"Build FAILED (rc={status.get('rc')}). STALE: preview withheld. Fix sources or retry chain_start."
    record.update(ok=False, stale=True, n_images=0, build_rc=status.get("rc"), error=str(details)[-500:])
    log(record)
    raise ValueError(message + "\n" + str(details)[-2000:])
