import logging
import time
from datetime import datetime, timedelta
from typing import Any

from django.apps import apps
from django.conf import settings
from django.core.exceptions import FieldDoesNotExist
from django.core.management import CommandError
from django.core.management.base import BaseCommand, CommandParser
from django.db import transaction
from django.db.models import DateField
from django.utils import timezone

from dbpurge import telemetry

logger = logging.getLogger(__name__)

# This is a placeholder value for the retention period in seconds.
# Users must replace this value with their desired retention period.
TIME_IN_SECS = 30 * 24 * 60 * 60  # 30 days in seconds

# Rows deleted per transaction when DB_PURGE_BATCH_SIZE is not set.
DEFAULT_BATCH_SIZE = 1000

# A policy takes exactly these keys. A missing key would otherwise surface as a
# TypeError at delete time, and an extra key as a TypeError after validation.
POLICY_KEYS = frozenset(
    {
        "app_name",
        "model_name",
        "time_based_column_name",
        "data_retention_num_seconds",
    }
)

# Used only when DB_PURGE_RETENTION_POLICIES is not set in Django settings.
DEFAULT_RETENTION_POLICIES = [
    {
        "app_name": "django_app_name_here",
        "model_name": "YourDjangoModelNameHere",
        "time_based_column_name": "timestamp",
        "data_retention_num_seconds": TIME_IN_SECS,
    },
    # Add more retention policies as needed
]


class Command(BaseCommand):
    help = "Delete expired database records based on the retention policy"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Validate and report the matching row count per policy, "
            "but delete nothing.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        dry_run: bool = options.get("dry_run", False)
        with telemetry.cron_span("dbpurge.db_purge", {"dbpurge.dry_run": dry_run}):
            self._run(dry_run)

    def _run(self, dry_run: bool) -> None:
        batch_size = self.get_batch_size()
        total_records = 0
        policies_run = 0
        retention_policies = getattr(
            settings, "DB_PURGE_RETENTION_POLICIES", DEFAULT_RETENTION_POLICIES
        )

        try:
            # Validate every policy before any count or delete, so one invalid
            # policy stops the whole run instead of leaving earlier policies
            # purged.
            for policy in retention_policies:
                self.validate_policy(policy)
            for policy in retention_policies:
                model_label = f"{policy['app_name']}.{policy['model_name']}"
                span_attributes: dict[str, str | bool | int] = {
                    "dbpurge.model_label": model_label,
                    "dbpurge.batch_size": batch_size,
                    "dbpurge.dry_run": dry_run,
                }
                with telemetry.cron_span("dbpurge.db_purge.policy", span_attributes):
                    if dry_run:
                        matching = self.count_expired_records(**policy)
                        self.stdout.write(
                            f"Dry run: {matching} {policy['app_name']}."
                            f"{policy['model_name']} records match, none deleted"
                        )
                        deleted = matching
                    else:
                        deleted = self.delete_expired_records(
                            **policy, batch_size=batch_size
                        )
                    telemetry.set_span_attributes({"dbpurge.row_count": deleted})
                total_records += deleted
                policies_run += 1
        finally:
            # Totals are set even when a policy fails, so the parent span shows
            # how far the run got.
            telemetry.set_span_attributes(
                {
                    "dbpurge.policies_run": policies_run,
                    "dbpurge.row_count": total_records,
                }
            )

        if dry_run:
            self.stdout.write(
                self.style.SUCCESS(
                    f"Total number of records that would be deleted: {total_records}"
                )
            )
        else:
            self.stdout.write(
                self.style.SUCCESS(f"Total number of deleted records: {total_records}")
            )

    def get_batch_size(self) -> int:
        """Return DB_PURGE_BATCH_SIZE, which must be a positive int (not bool)."""
        batch_size = getattr(settings, "DB_PURGE_BATCH_SIZE", DEFAULT_BATCH_SIZE)
        if isinstance(batch_size, bool) or not isinstance(batch_size, int):
            raise CommandError("DB_PURGE_BATCH_SIZE must be a positive integer.")
        if batch_size <= 0:
            raise CommandError("DB_PURGE_BATCH_SIZE must be a positive integer.")
        return batch_size

    def validate_policy(self, policy: Any) -> None:
        if not isinstance(policy, dict) or set(policy) != POLICY_KEYS:
            raise CommandError(
                "A retention policy must be a dict with exactly these keys: "
                f"{', '.join(sorted(POLICY_KEYS))}."
            )
        app_name = policy.get("app_name")
        model_name = policy.get("model_name")
        time_based_column_name = policy.get("time_based_column_name")
        data_retention_num_seconds = policy.get("data_retention_num_seconds")

        # Check if app_name and model_name are valid
        try:
            model = apps.get_model(app_label=app_name, model_name=model_name)
        except LookupError as exc:
            raise CommandError(
                f"Model '{model_name}' in app '{app_name}' not found"
            ) from exc

        # Check if time_based_column_name exists in the model's fields
        try:
            field = model._meta.get_field(time_based_column_name)
        except FieldDoesNotExist as exc:
            raise CommandError(
                f"Time-based column '{time_based_column_name}' does not exist "
                f"in model '{model_name}'."
            ) from exc

        # DateTimeField subclasses DateField. Any other column type would be
        # compared with the cutoff as text or as a number, which can match rows
        # that are not expired.
        if not isinstance(field, DateField):
            raise CommandError(
                f"Time-based column '{time_based_column_name}' on model "
                f"'{model_name}' must be a DateField or DateTimeField."
            )

        # Check if data_retention_num_seconds is a positive integer
        # bool is an int subclass, so True would otherwise mean "1 second".
        if (
            isinstance(data_retention_num_seconds, bool)
            or not isinstance(data_retention_num_seconds, int)
            or data_retention_num_seconds <= 0
        ):
            raise CommandError("data_retention_num_seconds must be a positive integer.")

    @staticmethod
    def _expired_queryset(
        model: Any, time_based_column_name: str, cutoff: datetime
    ) -> Any:
        return model.objects.filter(**{f"{time_based_column_name}__lte": cutoff})

    @staticmethod
    def _cutoff(data_retention_num_seconds: int) -> datetime:
        cutoff: datetime = timezone.now() - timedelta(
            seconds=data_retention_num_seconds
        )
        return cutoff

    def count_expired_records(
        self,
        app_name: str,
        model_name: str,
        time_based_column_name: str,
        data_retention_num_seconds: int,
    ) -> int:
        """Count rows past retention without deleting anything (for --dry-run)."""
        model = apps.get_model(app_label=app_name, model_name=model_name)
        cutoff = self._cutoff(data_retention_num_seconds)
        count: int = self._expired_queryset(
            model, time_based_column_name, cutoff
        ).count()
        return count

    def _delete_batch(
        self,
        model: Any,
        pks: list[Any],
        time_based_column_name: str,
        cutoff: datetime,
    ) -> int:
        """Delete one batch in its own transaction and return the rows deleted.

        The delete repeats the cutoff condition the select used, so a row whose
        time column was updated after the select no longer matches and is kept.
        The count comes from the delete itself, not from len(pks).
        """
        with transaction.atomic():
            _, per_model = (
                self._expired_queryset(model, time_based_column_name, cutoff)
                .filter(pk__in=pks)
                .delete()
            )
        deleted: int = per_model.get(model._meta.label, 0)
        return deleted

    def delete_expired_records(
        self,
        app_name: str,
        model_name: str,
        time_based_column_name: str,
        data_retention_num_seconds: int,
        batch_size: int = DEFAULT_BATCH_SIZE,
    ) -> int:
        """Delete expired rows in batches of at most batch_size.

        The age cutoff is computed once, so rows that age past it during the
        run wait for the next run. A row that stops matching mid-run (its time
        column is updated after it was selected) is kept. Each batch commits
        separately. If a batch
        fails, earlier batches stay deleted and CommandError reports how many
        rows were deleted before the failure.
        """
        logger.info(
            "Checking for %s %s DB records to delete which are "
            "beyond retention period...",
            app_name,
            model_name,
        )
        model = apps.get_model(app_label=app_name, model_name=model_name)
        start_time = time.time()
        min_age_records_to_delete = self._cutoff(data_retention_num_seconds)
        logger.info(
            "Executing delete query on %s %s records older than %s in batches of %s...",
            app_name,
            model_name,
            min_age_records_to_delete,
            batch_size,
        )
        deleted_count = 0
        batches = 0
        while True:
            batch_number = batches + 1
            try:
                pks = list(
                    self._expired_queryset(
                        model, time_based_column_name, min_age_records_to_delete
                    )
                    .order_by("pk")
                    .values_list("pk", flat=True)[:batch_size]
                )
                if not pks:
                    break
                batch_deleted = self._delete_batch(
                    model, pks, time_based_column_name, min_age_records_to_delete
                )
            except Exception as exc:
                logger.error(
                    "Batch %s of %s %s purge failed after deleting %s records",
                    batch_number,
                    app_name,
                    model_name,
                    deleted_count,
                )
                telemetry.set_span_attributes(
                    {"dbpurge.row_count": deleted_count, "dbpurge.batch_count": batches}
                )
                raise CommandError(
                    f"Purge of {app_name}.{model_name} failed on batch "
                    f"{batch_number} after deleting {deleted_count} records: {exc}"
                ) from exc
            deleted_count += batch_deleted
            batches += 1
            # Decided on rows selected, not rows deleted, so a skipped row
            # cannot make a full batch look like the last one.
            if len(pks) < batch_size:
                break
        telemetry.set_span_attributes({"dbpurge.batch_count": batches})
        took = time.time() - start_time
        logger.info(
            "Done deleting %s %s DB records to delete which are "
            "beyond retention period. Took %s secs. Deleted %s records "
            "in %s batches.",
            app_name,
            model_name,
            took,
            deleted_count,
            batches,
        )
        return deleted_count
