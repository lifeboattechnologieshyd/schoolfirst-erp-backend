from pathlib import Path

##############################################
#         CRON Jobs & Task Scheduling        #
##############################################
BASE_DIR = Path(__file__).resolve().parent.parent



CRONJOBS = [


    ("5 0 * * *","django.core.management.call_command",["schedule_daily_words"],),

    ("30 1 * * *", "django.core.management.call_command", ["sync_push_topics"],),






]
