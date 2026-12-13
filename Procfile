bot: python -m playlist_bot.main
worker: celery -A playlist_bot.worker.celery_app worker -l info --concurrency 4 --max-tasks-per-child=20 --soft-time-limit=3600 --time-limit=3900
