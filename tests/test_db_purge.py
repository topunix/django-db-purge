import io
import unittest
from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.core.exceptions import FieldDoesNotExist
from django.core.management import CommandError, call_command
from django.db import connection
from django.db.models.query import QuerySet
from django.test import TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from dbpurge.management.commands.db_purge import Command
from tests.models import SampleRecord


class TestDBRetentionPolicy(unittest.TestCase):
    def test_policy_validation(self):
        # Valid policy
        valid_policy = {
            "app_name": "tests",
            "model_name": "SampleRecord",
            "time_based_column_name": "created_at",
            "data_retention_num_seconds": 86400 * 7 * 8,  # 8 weeks
        }
        cmd = Command()
        cmd.validate_policy(valid_policy)  # No error should be raised

    @patch("dbpurge.management.commands.db_purge.apps.get_model")
    def test_nonexistent_time_based_column(self, mock_get_model):
        # Mock existing model
        mock_model = MagicMock()
        mock_model._meta.get_field.side_effect = FieldDoesNotExist
        mock_get_model.return_value = mock_model

        policy = {
            "app_name": "mock_app",
            "model_name": "MockModel",
            "time_based_column_name": "non_existent_column",
            "data_retention_num_seconds": 86400 * 7 * 8,  # 8 weeks
        }
        cmd = Command()
        with self.assertRaises(CommandError):
            cmd.validate_policy(policy)


class TestRetentionPoliciesFromSettings(TestCase):
    @override_settings(
        DB_PURGE_RETENTION_POLICIES=[
            {
                "app_name": "tests",
                "model_name": "SampleRecord",
                "time_based_column_name": "created_at",
                "data_retention_num_seconds": 3600,
            },
        ]
    )
    def test_deletes_only_records_past_the_configured_retention(self):
        stale = SampleRecord.objects.create(
            created_at=timezone.now() - timedelta(days=10), label="stale"
        )
        fresh = SampleRecord.objects.create(created_at=timezone.now(), label="fresh")

        call_command("db_purge")

        self.assertFalse(SampleRecord.objects.filter(pk=stale.pk).exists())
        self.assertTrue(SampleRecord.objects.filter(pk=fresh.pk).exists())


POLICY = {
    "app_name": "tests",
    "model_name": "SampleRecord",
    "time_based_column_name": "created_at",
    "data_retention_num_seconds": 3600,
}
INVALID_BATCH_SIZES = [0, -1, "10", 1.5, True, None]
COMMAND = "dbpurge.management.commands.db_purge"


def make_records(expired: int, fresh: int = 0) -> None:
    old = timezone.now() - timedelta(days=10)
    now = timezone.now()
    SampleRecord.objects.bulk_create(
        [SampleRecord(created_at=old, label="stale") for _ in range(expired)]
        + [SampleRecord(created_at=now, label="fresh") for _ in range(fresh)]
    )


def run_command(*args: str) -> str:
    out = io.StringIO()
    call_command("db_purge", *args, stdout=out, no_color=True)
    return out.getvalue()


@override_settings(DB_PURGE_RETENTION_POLICIES=[POLICY])
class TestBatchedDeletion(TestCase):
    def count_delete_queries(self, ctx: CaptureQueriesContext) -> int:
        return sum(1 for q in ctx.captured_queries if q["sql"].startswith("DELETE"))

    @override_settings(DB_PURGE_BATCH_SIZE=10)
    def test_deletes_in_more_than_one_batch(self):
        make_records(expired=25, fresh=3)

        with CaptureQueriesContext(connection) as ctx:
            output = run_command()

        self.assertEqual(self.count_delete_queries(ctx), 3)
        self.assertEqual(SampleRecord.objects.filter(label="stale").count(), 0)
        self.assertEqual(SampleRecord.objects.filter(label="fresh").count(), 3)
        self.assertIn("Total number of deleted records: 25", output)

    @override_settings(DB_PURGE_BATCH_SIZE=10)
    def test_matches_equal_to_batch_size(self):
        make_records(expired=10, fresh=1)

        with CaptureQueriesContext(connection) as ctx:
            output = run_command()

        self.assertEqual(self.count_delete_queries(ctx), 1)
        self.assertEqual(SampleRecord.objects.count(), 1)
        self.assertIn("Total number of deleted records: 10", output)

    @override_settings(DB_PURGE_BATCH_SIZE=10)
    def test_matches_below_batch_size(self):
        make_records(expired=4, fresh=1)

        output = run_command()

        self.assertEqual(SampleRecord.objects.count(), 1)
        self.assertIn("Total number of deleted records: 4", output)

    @override_settings(DB_PURGE_BATCH_SIZE=10)
    def test_zero_matches(self):
        make_records(expired=0, fresh=2)

        with CaptureQueriesContext(connection) as ctx:
            output = run_command()

        self.assertEqual(self.count_delete_queries(ctx), 0)
        self.assertEqual(SampleRecord.objects.count(), 2)
        self.assertIn("Total number of deleted records: 0", output)

    def test_default_batch_size_is_1000(self):
        make_records(expired=1001)

        with CaptureQueriesContext(connection) as ctx:
            run_command()

        self.assertEqual(self.count_delete_queries(ctx), 2)
        self.assertEqual(SampleRecord.objects.count(), 0)

    @override_settings(DB_PURGE_BATCH_SIZE=10)
    def test_cutoff_is_computed_once_per_policy(self):
        start = timezone.now()
        # Not expired at the start of the run, but expired one day later.
        SampleRecord.objects.create(
            created_at=start - timedelta(minutes=30), label="late"
        )
        make_records(expired=25)
        clock = {"now": start}
        real_delete_batch = Command._delete_batch

        def delete_batch_then_advance_clock(self, *args):
            deleted = real_delete_batch(self, *args)
            clock["now"] = start + timedelta(days=1)
            return deleted

        with (
            patch(f"{COMMAND}.timezone.now", side_effect=lambda: clock["now"]) as now,
            patch.object(Command, "_delete_batch", delete_batch_then_advance_clock),
        ):
            run_command()

        self.assertEqual(now.call_count, 1)
        self.assertEqual(
            list(SampleRecord.objects.values_list("label", flat=True)), ["late"]
        )

    @override_settings(DB_PURGE_BATCH_SIZE=10)
    def test_row_that_stops_matching_mid_run_is_kept(self):
        make_records(expired=10)
        victim = SampleRecord.objects.order_by("pk").first()
        real_delete_batch = Command._delete_batch

        def refresh_victim_then_delete(self, *args):
            # The row was selected as expired; now it is touched before the delete.
            SampleRecord.objects.filter(pk=victim.pk).update(created_at=timezone.now())
            return real_delete_batch(self, *args)

        with patch.object(Command, "_delete_batch", refresh_victim_then_delete):
            output = run_command()

        self.assertEqual(
            list(SampleRecord.objects.values_list("pk", flat=True)), [victim.pk]
        )
        self.assertIn("Total number of deleted records: 9", output)

    @override_settings(DB_PURGE_BATCH_SIZE=10)
    def test_skipped_row_does_not_end_the_run_early(self):
        make_records(expired=25)
        victim = SampleRecord.objects.order_by("pk").first()
        real_delete_batch = Command._delete_batch
        touched = []

        def refresh_victim_in_first_batch(self, *args):
            if not touched:
                touched.append(1)
                SampleRecord.objects.filter(pk=victim.pk).update(
                    created_at=timezone.now()
                )
            return real_delete_batch(self, *args)

        with patch.object(Command, "_delete_batch", refresh_victim_in_first_batch):
            output = run_command()

        self.assertEqual(
            list(SampleRecord.objects.values_list("pk", flat=True)), [victim.pk]
        )
        self.assertIn("Total number of deleted records: 24", output)


@override_settings(DB_PURGE_RETENTION_POLICIES=[POLICY])
class TestBatchFailure(TransactionTestCase):
    @override_settings(DB_PURGE_BATCH_SIZE=10)
    def test_earlier_batches_stay_deleted_and_run_stops(self):
        make_records(expired=35, fresh=2)
        real_delete_batch = Command._delete_batch
        calls = []

        def fail_on_third_batch(self, model, pks, *args):
            calls.append(len(pks))
            if len(calls) == 3:
                raise RuntimeError("boom")
            return real_delete_batch(self, model, pks, *args)

        with (
            patch.object(Command, "_delete_batch", fail_on_third_batch),
            self.assertRaises(CommandError) as ctx,
        ):
            run_command()

        self.assertIn("after deleting 20 records", str(ctx.exception))
        self.assertIn("batch 3", str(ctx.exception))
        self.assertEqual(len(calls), 3)  # no batch ran after the failure
        self.assertEqual(SampleRecord.objects.filter(label="stale").count(), 15)
        self.assertEqual(SampleRecord.objects.filter(label="fresh").count(), 2)

    @override_settings(DB_PURGE_BATCH_SIZE=10)
    def test_failed_batch_rolls_back_only_itself(self):
        make_records(expired=25)
        real_delete = QuerySet.delete
        deletes = []

        def delete_then_fail_on_second(queryset):
            deletes.append(1)
            result = real_delete(queryset)
            if len(deletes) == 2:
                raise RuntimeError("late failure")
            return result

        with (
            patch.object(QuerySet, "delete", delete_then_fail_on_second),
            self.assertRaises(CommandError) as ctx,
        ):
            run_command()

        self.assertIn("after deleting 10 records", str(ctx.exception))
        self.assertEqual(SampleRecord.objects.count(), 15)


class TestBatchSizeValidation(TestCase):
    def test_invalid_batch_size_raises_before_any_query(self):
        for value in INVALID_BATCH_SIZES:
            for args in ([], ["--dry-run"]):
                with self.subTest(value=value, args=args):
                    make_records(expired=3)
                    with (
                        override_settings(
                            DB_PURGE_RETENTION_POLICIES=[POLICY],
                            DB_PURGE_BATCH_SIZE=value,
                        ),
                        CaptureQueriesContext(connection) as ctx,
                        self.assertRaises(CommandError),
                    ):
                        run_command(*args)
                    self.assertEqual(len(ctx.captured_queries), 0)
                    self.assertEqual(SampleRecord.objects.count(), 3)
                    SampleRecord.objects.all().delete()


class TestPolicyValidation(TestCase):
    def test_missing_time_column_raises_command_error_and_deletes_nothing(self):
        make_records(expired=3)
        bad = dict(POLICY, time_based_column_name="no_such_column")
        for args in ([], ["--dry-run"]):
            with self.subTest(args=args):
                with (
                    override_settings(DB_PURGE_RETENTION_POLICIES=[bad]),
                    self.assertRaisesMessage(CommandError, "does not exist"),
                ):
                    run_command(*args)
                self.assertEqual(SampleRecord.objects.count(), 3)

    def test_bool_retention_raises_command_error_and_deletes_nothing(self):
        # make_records creates rows 10 days old, so True (1 second) would match.
        for value in (True, False):
            for args in ([], ["--dry-run"]):
                with self.subTest(value=value, args=args):
                    make_records(expired=3)
                    bad = dict(POLICY, data_retention_num_seconds=value)
                    with (
                        override_settings(DB_PURGE_RETENTION_POLICIES=[bad]),
                        self.assertRaisesMessage(
                            CommandError,
                            "data_retention_num_seconds must be a positive integer.",
                        ),
                    ):
                        run_command(*args)
                    self.assertEqual(SampleRecord.objects.count(), 3)
                    SampleRecord.objects.all().delete()

    def test_wrong_policy_shape_raises_command_error(self):
        extra = dict(POLICY, batch_size=5)
        cases = {
            "extra key": extra,
            "non-dict": ["tests", "SampleRecord", "created_at", 3600],
            "none": None,
            **{
                f"missing {key}": {k: v for k, v in POLICY.items() if k != key}
                for key in POLICY
            },
        }
        for name, bad in cases.items():
            with (
                self.subTest(case=name),
                self.assertRaisesMessage(
                    CommandError, "must be a dict with exactly these keys"
                ),
            ):
                Command().validate_policy(bad)

    def test_wrong_shape_after_a_valid_policy_deletes_nothing(self):
        make_records(expired=3)
        bad = dict(POLICY, batch_size=5)
        for args in ([], ["--dry-run"]):
            with self.subTest(args=args):
                with (
                    override_settings(DB_PURGE_RETENTION_POLICIES=[POLICY, bad]),
                    self.assertRaisesMessage(CommandError, "exactly these keys"),
                ):
                    run_command(*args)
                self.assertEqual(SampleRecord.objects.count(), 3)

    def test_non_date_time_column_raises_command_error_and_deletes_nothing(self):
        # "0000" sorts below any ISO timestamp, so a text comparison against the
        # cutoff would match this row if the column type were not checked.
        SampleRecord.objects.create(created_at=timezone.now(), label="0000")
        bad = dict(POLICY, time_based_column_name="label")
        for args in ([], ["--dry-run"]):
            with self.subTest(args=args):
                with (
                    override_settings(DB_PURGE_RETENTION_POLICIES=[bad]),
                    self.assertRaisesMessage(
                        CommandError, "must be a DateField or DateTimeField."
                    ),
                ):
                    run_command(*args)
                self.assertEqual(SampleRecord.objects.count(), 1)

    def test_non_date_time_column_after_a_valid_policy_deletes_nothing(self):
        make_records(expired=3)
        bad = dict(POLICY, time_based_column_name="label")
        with (
            override_settings(DB_PURGE_RETENTION_POLICIES=[POLICY, bad]),
            self.assertRaises(CommandError),
        ):
            run_command()
        self.assertEqual(SampleRecord.objects.count(), 3)

    def test_date_and_datetime_columns_validate(self):
        date_policy = dict(POLICY, model_name="PolicyRecord")
        for column in ("created_at", "due_on"):
            with self.subTest(column=column):
                Command().validate_policy(
                    dict(date_policy, time_based_column_name=column)
                )

    def test_invalid_policy_after_a_valid_one_stops_the_run_before_any_delete(self):
        make_records(expired=3)
        bad = dict(POLICY, data_retention_num_seconds=-5)
        with (
            override_settings(DB_PURGE_RETENTION_POLICIES=[POLICY, bad]),
            self.assertRaises(CommandError),
        ):
            run_command()
        self.assertEqual(SampleRecord.objects.count(), 3)

    def test_invalid_policy_after_a_valid_one_writes_no_dry_run_output(self):
        make_records(expired=3)
        bad = dict(POLICY, data_retention_num_seconds=-5)
        out = io.StringIO()
        with (
            override_settings(DB_PURGE_RETENTION_POLICIES=[POLICY, bad]),
            self.assertRaises(CommandError),
        ):
            call_command("db_purge", "--dry-run", stdout=out, no_color=True)
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(SampleRecord.objects.count(), 3)


@override_settings(DB_PURGE_RETENTION_POLICIES=[POLICY], DB_PURGE_BATCH_SIZE=10)
class TestDryRun(TestCase):
    def test_reports_count_and_deletes_nothing(self):
        make_records(expired=25, fresh=2)

        output = run_command("--dry-run")

        self.assertIn("25 tests.SampleRecord records match", output)
        self.assertIn("would be deleted: 25", output)
        self.assertEqual(SampleRecord.objects.count(), 27)

    def test_reports_each_policy(self):
        make_records(expired=5, fresh=2)
        loose = dict(POLICY, data_retention_num_seconds=1)
        with override_settings(DB_PURGE_RETENTION_POLICIES=[POLICY, loose]):
            output = run_command("--dry-run")

        self.assertEqual(output.count("records match, none deleted"), 2)
        self.assertEqual(SampleRecord.objects.count(), 7)

    def test_rejects_an_invalid_policy_like_a_real_run(self):
        bad = dict(POLICY, data_retention_num_seconds=-5)
        with override_settings(DB_PURGE_RETENTION_POLICIES=[bad]):
            for args in ([], ["--dry-run"]):
                with self.subTest(args=args), self.assertRaises(CommandError):
                    run_command(*args)


@override_settings(DB_PURGE_RETENTION_POLICIES=[POLICY], DB_PURGE_BATCH_SIZE=10)
class TestCompletionLog(TestCase):
    def test_completion_line_carries_the_count_not_the_queryset(self):
        make_records(expired=25)

        with self.assertLogs(COMMAND, level="INFO") as logs:
            run_command()

        done = [r for r in logs.records if r.getMessage().startswith("Done deleting")]
        self.assertEqual(len(done), 1)
        self.assertIn("Deleted 25 records in 3 batches", done[0].getMessage())
        for arg in done[0].args:
            self.assertIsInstance(arg, (str, int, float))

    def test_completion_log_runs_no_query(self):
        make_records(expired=3)
        with patch(f"{COMMAND}.logger") as log:
            run_command()
        done = [c for c in log.info.call_args_list if c.args[0].startswith("Done")]
        self.assertEqual(len(done), 1)
        # Formatting the logged args must not touch the database.
        with self.assertNumQueries(0):
            done[0].args[0] % done[0].args[1:]


if __name__ == "__main__":
    unittest.main()
