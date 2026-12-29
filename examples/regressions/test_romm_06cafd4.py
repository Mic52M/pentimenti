"""Scenarios for "fix cron_string in update_switch_titledb": what the server schedules when it
starts with the settings of env.template, where every scheduled task is off."""
import pentimenti

from tasks.scheduled.cleanup_orphaned_resources import cleanup_orphaned_resources_task
from tasks.scheduled.update_switch_titledb import update_switch_titledb_task


@pentimenti.expect("change")
def test_the_switch_index_is_scheduled():
    update_switch_titledb_task.init()


@pentimenti.expect("same")
def test_the_cleanup_of_files_stays_as_configured():
    cleanup_orphaned_resources_task.init()
