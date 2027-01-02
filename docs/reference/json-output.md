---
title: JSON output — stable schema for scripting and automation
description: The JSON array, object, and NDJSON streaming formats emitted by killpy list, find, and info, with example payloads you can pipe straight into jq.
---

# JSON Output

The `list` command can emit either a JSON array or NDJSON.

## `--json`

```bash
killpy list --json
```

This returns a JSON array of environment objects.

Example shape:

```json
[
  {
    "path": "projects/demo/.venv",
    "absolute_path": "/home/user/projects/demo/.venv",
    "name": "/home/user/projects/demo/.venv",
    "type": "venv",
    "last_modified": "2026-04-02T10:00:00",
    "size_bytes": 183500800,
    "size_human": "175.0 MB",
    "managed_by": null,
    "is_system_critical": false
  }
]
```

## `--json-stream`

```bash
killpy list --json-stream
```

This emits one JSON object per line as results become available.

Example:

```json
{"path": "projects/demo/.venv", "absolute_path": "/home/user/projects/demo/.venv", "name": "/home/user/projects/demo/.venv", "type": "venv", "last_modified": "2026-04-02T10:00:00", "size_bytes": 183500800, "size_human": "175.0 MB", "managed_by": null, "is_system_critical": false}
```

NDJSON is useful when you want to pipe results into `jq` or process them incrementally.

## `killpy find --json`

```bash
killpy find "requests>=2.28" --json
```

Returns a JSON array of environment objects, each extended with a `matched_version` field reflecting the exact version installed in that environment.

Example shape:

```json
[
  {
    "path": "projects/api/.venv",
    "absolute_path": "/home/user/projects/api/.venv",
    "name": "/home/user/projects/api/.venv",
    "type": "venv",
    "last_modified": "2026-04-02T10:00:00",
    "size_bytes": 183500800,
    "size_human": "175.0 MB",
    "managed_by": null,
    "is_system_critical": false,
    "matched_version": "2.31.0"
  }
]
```

The `matched_version` field contains the version string as read from the package's `METADATA` file.

## `killpy info --json`

```bash
killpy info .venv --json
```

Returns a single JSON object describing the environment, its detected Python version, and its installed packages sorted alphabetically by name.

Example shape:

```json
{
  "path": ".venv",
  "absolute_path": "/home/user/project/.venv",
  "name": ".venv",
  "python_version": "3.12.7",
  "last_modified": "2026-04-02T10:00:00+00:00",
  "size_bytes": 54393984,
  "size_human": "51.88 MB",
  "package_count": 2,
  "packages": [
    {
      "name": "click",
      "version": "8.1.8"
    },
    {
      "name": "requests",
      "version": "2.32.3"
    }
  ]
}
```

When the Python version cannot be determined, `python_version` is `null`. When no distributions are found, `package_count` is `0` and `packages` is `[]`.
