# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Publish a review tree without touching Git or trusting an on-disk manifest."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .project_review import compare_reviews, review_path


def _check_location(path):
    if path.is_symlink() or getattr(path, 'is_junction', lambda: False)():
        raise ValueError(f'审阅目录不能经过符号链接或目录联接。{path}')


def _destination(root, relative):
    parts = relative.split('/')
    if any(not p or p in {'.', '..'} or '\\' in p or ':' in p or p.casefold() == '.git' for p in parts):
        raise ValueError('无效的审阅文件路径。')
    path = root
    for part in parts:
        path = path / part
        _check_location(path)
    if path.exists() and not path.is_file():
        raise ValueError(f'审阅文件路径已被占用。{relative}')
    return path


def _matches(paths, files):
    return all(paths[key].is_file() and paths[key].read_bytes() == value for key, value in files.items())


def _publish(root, files, previous, comparison):
    _check_location(root)
    if root.exists() and not root.is_dir():
        raise ValueError('输出路径必须是目录。')
    paths = {key: _destination(root, key) for key in files.keys() | previous.keys()}
    if _matches(paths, files) and not any(paths[k].exists() for k in previous.keys() - files.keys()):
        return 'unchanged'
    updating = any(path.exists() for path in paths.values())
    if updating:
        if not previous or not _matches(paths, previous) or any(paths[k].exists() for k in files.keys() - previous.keys()):
            raise ValueError('目录内容与指定的原工程不一致。请保留本地修改，另选新目录或指定匹配的原工程。')
        if comparison['unverified_count']:
            raise ValueError('有对象未读出，无法确认是否移除。请导出到新目录查看 coverage.json。')
    else:
        previous = {}
    changed = sorted(key for key in files.keys() | previous.keys() if files.get(key) != previous.get(key))
    # Stage everything first. Only replace files proven to match the supplied old project.
    root.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root.parent, prefix='.gx-review-') as temp:
        staging = Path(temp)
        for key in changed:
            if key in files:
                target = staging / key
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(files[key])
        if not root.exists():
            staging.rename(root)
            return 'created'
        applied = []
        try:
            for key in changed:
                target = _destination(root, key)
                target.parent.mkdir(parents=True, exist_ok=True)
                if key in previous:
                    if target.read_bytes() != previous[key]:
                        raise ValueError(f'审阅文件已变化。{key}')
                    if key in files:
                        os.replace(staging / key, target)
                    else:
                        target.unlink()
                else:
                    # Exclusive creation also protects files added while staging.
                    with target.open('xb') as handle:
                        applied.append(key)
                        handle.write(files[key])
                    continue
                applied.append(key)
        except Exception:
            for key in reversed(applied):
                if key in previous:
                    paths[key].write_bytes(previous[key])
                else:
                    paths[key].unlink(missing_ok=True)
            raise
    return 'updated' if updating else 'created'


def export_review(review, output_dir, *, before=None):
    root = Path(os.path.abspath(Path(output_dir).expanduser()))
    if root.parent == root or any(part.rstrip(' .').casefold() == '.git'
                                  for path in (root, root.resolve()) for part in path.parts):
        raise ValueError('请指定独立审阅子目录。')
    files = review.files()
    comparison = compare_reviews(before, review) if before else None
    status = _publish(root, files, before.files() if before else {}, comparison)
    counts = {}
    for note in review.notes:
        counts[note['status']] = counts.get(note['status'], 0) + 1
    result = dict(status=status, output_dir=str(root), format=review.format, cpu=review.cpu,
                  program_count=len(review.programs), file_count=len(files),
                  coverage='coverage.json', exception_counts=counts)
    if comparison is not None:
        result['comparison'] = comparison
    return result


def main():
    parser = argparse.ArgumentParser(description='Export one GXW or GX3 project for Git review.')
    parser.add_argument('path', type=Path)
    parser.add_argument('output_dir', type=Path)
    parser.add_argument('--base', type=Path, help='Compare with this original project and allow refreshing its unchanged export')
    args = parser.parse_args()
    try:
        result = export_review(review_path(args.path), args.output_dir,
                               before=review_path(args.base) if args.base else None)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
