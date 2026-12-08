# Python RPC text conversion

This package registers a UTF-8 line-ending converter as an Operation, workflow
node and Studio tool. Its peer uses a dedicated Python environment and the same
task protocol as the Rust RPC package. It requests `host.taskInfo` and
`host.fileInfo`, reports progress, writes only the granted output and handles
shutdown. The peer imports no pymss or host dependencies.

This is an experimental source template, not a catalog or preinstalled plugin.
Requires pymss 2.3.0 or newer for the RPC process adapter and isolated Python
profiles.

Studio prepares the environment as part of its ordinary installation
transaction. For CLI use, explicitly prepare first:

```bash
pymss ops prepare-python /path/to/python_rpc_text --profiles-dir /stable/path/profiles
pymss ops run example.python_rpc_text.normalize --input source=/path/to/input.txt --output-dir /path/to/output
```

The plugin must also be in the CLI's configured plugin directory. The profile
store must stay at its original path. This package uses only the standard
library, so its lock has an empty wheel list. Plugins with third-party
dependencies must supply the complete compatible local wheel closure, with real
SHA-256 hashes and target mappings. Preparing an environment never builds source
packages or borrows host site-packages.

Only Windows x86_64 with standard Python 3.12 has been exercised locally.
Platform fields declare intended scope and do not establish macOS/Linux or
packaged embedded-runtime support. Profiles are not an OS sandbox. The package
has no page of its own: Studio builds its tool from the operation description
through `form_operations`, which requires a Studio release that supports it.
