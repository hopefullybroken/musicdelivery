from playlist_bot.processing.tasks import celery_app


def main() -> None:
    celery_app.worker_main(["worker", "--loglevel=info"])
