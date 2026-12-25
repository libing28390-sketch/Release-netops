"""Thin ASGI entrypoint delegating application assembly to core.app_bootstrap."""
import os
import sys

if os.environ.get("NODE_ENV") == "development":
    sys.dont_write_bytecode = True

_BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from core.app_bootstrap import (  # noqa: E402, F401
    SPAStaticFiles,
    SelectiveGZipMiddleware,
    _bg_init,
    _daily_db_maintenance,
    _is_static_asset_path,
    _register_periodic_scheduler_jobs,
    _safe_logged_path,
    add_request_id_and_log,
    app,
    lifespan,
    open_api_app,
    seed_data,
)

if __name__ == "__main__":
    import uvicorn
    import os
    port = int(os.environ.get("PORT", "5010"))
    workers = int(os.environ.get("WORKERS", "1"))
    is_dev = os.environ.get("NODE_ENV") == "development"
    # The Windows supervisor owns reloads when it sets NEXORA_DEV_RELOAD=0.
    use_reload = is_dev and os.environ.get("NEXORA_DEV_RELOAD", "1") != "0"
    backend_directory = os.path.dirname(os.path.abspath(__file__))
    reload_kwargs = (
        {
            'reload': True,
            # The project root also contains node_modules, generated frontend
            # builds, and validation snapshots. Watching those trees causes
            # unrelated file activity to wake the Python reloader.
            'reload_dirs': [backend_directory],
            # Test runs and generated artifacts live below backend/ but are not
            # runtime application code; watching them needlessly restarts the
            # development server after every test or benchmark write.
            'reload_excludes': [ os.path.join(backend_directory, 'tests'),  os.path.join(backend_directory, 'artifacts'),],
        }
        if use_reload
        else {}
    )
    # Bind to loopback by default — production deployments should sit
    # behind Nginx (which forwards 127.0.0.1:$PORT). Override with
    # `HOST=0.0.0.0` only when the backend really must accept external
    # traffic directly (e.g. running outside a reverse proxy).
    host = os.environ.get("HOST", "127.0.0.1")
    if workers > 1:
        uvicorn.run("main:app", host=host, port=port, workers=workers, loop="auto", access_log=False)
    else:
        uvicorn.run("main:app", host=host, port=port, loop="auto", access_log=False, **reload_kwargs)
