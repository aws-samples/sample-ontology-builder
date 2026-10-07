"""knoria_ops with the deployed worker's KNORIA_* settings loaded first: `evaluate` invokes
the worker asynchronously, which reads them before knoria_ops would load them itself
(2026-10-06). n3-parallel.sh runs its evaluations through this."""

import sys

sys.path.insert(0, "scripts")
import knoria_ops

knoria_ops.load_deployed_settings()
sys.argv = ["knoria_ops.py", *sys.argv[1:]]
sys.exit(knoria_ops.main())
