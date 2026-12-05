from datetime import timedelta

from django.db import DatabaseError, connection, transaction
from django.db.models import ProtectedError
from django.test import TestCase
from django.utils import timezone

from accounts.models import Role
from audit.models import AuditAction, AuditImmutableError, AuditTrail
from audit.services import write_audit
from testsupport.db import refused_by_database
from testsupport.factories import make_user


class WriteAuditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.reporter = make_user(Role.REPORTER)

    def test_an_action_by_a_person_records_who_what_and_when(self):
        before = timezone.now()
        entry = write_audit(
            actor=self.reporter, action=AuditAction.INCIDENT_SUBMITTED, entity_name="IncidentReport", record_id=42
        )
        entry.refresh_from_db()

        self.assertEqual(entry.performed_by, self.reporter)
        self.assertEqual((entry.action, entry.entity_name, entry.record_id), ("INCIDENT_SUBMITTED", "IncidentReport", 42))
        self.assertTrue(before <= entry.performed_at <= timezone.now())

    def test_a_caller_that_already_read_the_clock_can_pass_that_instant(self):
        instant = timezone.now() - timedelta(days=3)
        entry = write_audit(
            actor=self.reporter, action=AuditAction.INCIDENT_SUBMITTED, entity_name="IncidentReport", record_id=1, at=instant
        )
        entry.refresh_from_db()
        self.assertEqual(entry.performed_at, instant)

    def test_access_denied_is_a_person_action_and_records_the_refused_account(self):
        entry = write_audit(
            actor=self.reporter,
            action=AuditAction.ACCESS_DENIED,
            entity_name="IncidentReport",
            record_id=42,
        )
        entry.refresh_from_db()
        self.assertEqual(entry.performed_by, self.reporter)
        self.assertEqual((entry.action, entry.entity_name, entry.record_id), ("ACCESS_DENIED", "IncidentReport", 42))

    def test_access_denied_without_an_actor_is_refused(self):
        with self.assertRaisesMessage(ValueError, "an actor is required"):
            write_audit(
                actor=None,
                action=AuditAction.ACCESS_DENIED,
                entity_name="IncidentReport",
                record_id=1,
            )
        self.assertEqual(AuditTrail.objects.count(), 0)

    def test_a_system_action_is_recorded_with_no_actor(self):
        entry = write_audit(
            actor=None, action=AuditAction.SYSTEM_WARNING_COMPLETED, entity_name="Sanction", record_id=7
        )
        entry.refresh_from_db()
        self.assertIsNone(entry.performed_by)
        self.assertEqual(entry.action, "SYSTEM_WARNING_COMPLETED")

    def test_an_action_by_a_person_without_an_actor_is_refused(self):
        with self.assertRaisesMessage(ValueError, "an actor is required"):
            write_audit(actor=None, action=AuditAction.DECISION_APPROVED, entity_name="Sanction", record_id=1)
        self.assertEqual(AuditTrail.objects.count(), 0)

    def test_a_system_action_cannot_name_a_person(self):
        with self.assertRaisesMessage(ValueError, "must not have an actor"):
            write_audit(
                actor=self.reporter, action=AuditAction.SYSTEM_DISMISSAL_EFFECTIVE, entity_name="Sanction", record_id=1
            )

    def test_a_system_action_must_concern_a_sanction(self):
        with self.assertRaisesMessage(ValueError, "concerns a Sanction"):
            write_audit(actor=None, action=AuditAction.SYSTEM_WARNING_COMPLETED, entity_name="Appeal", record_id=1)

    def test_an_unknown_action_is_refused(self):
        with self.assertRaisesMessage(ValueError, "Unknown audit action"):
            write_audit(actor=self.reporter, action="SOMETHING_ELSE", entity_name="Sanction", record_id=1)

    def test_an_entry_rolls_back_with_the_change_it_belongs_to(self):
        class Boom(Exception):
            pass

        with self.assertRaises(Boom):
            with transaction.atomic():
                write_audit(
                    actor=self.reporter, action=AuditAction.INCIDENT_SUBMITTED, entity_name="IncidentReport", record_id=1
                )
                raise Boom
        self.assertEqual(AuditTrail.objects.count(), 0)


class ActorRuleEnforcedByTheDatabaseTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.reporter = make_user(Role.REPORTER)

    def assert_database_refuses(self, rule, **fields):
        with refused_by_database(self, rule):
            AuditTrail.objects.create(record_id=1, **fields)

    def test_a_person_action_without_an_actor_is_refused(self):
        self.assert_database_refuses(
            "audit_audittrail_actor_iff_person_action",
            performed_by=None, action=AuditAction.INCIDENT_SUBMITTED, entity_name="IncidentReport",
        )

    def test_a_system_action_with_an_actor_is_refused(self):
        self.assert_database_refuses(
            "audit_audittrail_actor_iff_person_action",
            performed_by=self.reporter, action=AuditAction.SYSTEM_WARNING_COMPLETED, entity_name="Sanction",
        )

    def test_a_system_action_for_another_entity_is_refused(self):
        self.assert_database_refuses(
            "audit_audittrail_actor_iff_person_action",
            performed_by=None, action=AuditAction.SYSTEM_DISMISSAL_EFFECTIVE, entity_name="Appeal",
        )

    def test_an_action_outside_the_controlled_vocabulary_is_refused(self):
        self.assert_database_refuses(
            "audit_audittrail_action_valid", performed_by=self.reporter, action="MADE_UP", entity_name="Sanction"
        )

    def test_access_denied_without_an_actor_is_refused_by_the_database(self):
        self.assert_database_refuses(
            "audit_audittrail_actor_iff_person_action",
            performed_by=None, action=AuditAction.ACCESS_DENIED, entity_name="IncidentReport",
        )

    def test_access_denied_with_an_actor_is_accepted(self):
        AuditTrail.objects.create(
            performed_by=self.reporter,
            action=AuditAction.ACCESS_DENIED,
            entity_name="IncidentReport",
            record_id=1,
        )
        self.assertEqual(AuditTrail.objects.get().action, AuditAction.ACCESS_DENIED)

    def test_the_two_permitted_shapes_are_accepted(self):
        AuditTrail.objects.create(
            performed_by=self.reporter, action=AuditAction.DECISION_APPROVED, entity_name="Sanction", record_id=1
        )
        AuditTrail.objects.create(
            performed_by=None, action=AuditAction.SYSTEM_DISMISSAL_EFFECTIVE, entity_name="Sanction", record_id=1
        )
        self.assertEqual(AuditTrail.objects.count(), 2)


class AppendOnlyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.reporter = make_user(Role.REPORTER)

    def setUp(self):
        self.entry = write_audit(
            actor=self.reporter, action=AuditAction.INCIDENT_SUBMITTED, entity_name="IncidentReport", record_id=5
        )

    def test_the_application_refuses_to_change_or_remove_an_entry(self):
        fetched = AuditTrail.objects.get(pk=self.entry.pk)
        fetched.action = AuditAction.DECISION_APPROVED
        with self.assertRaises(AuditImmutableError):
            fetched.save()
        with self.assertRaises(AuditImmutableError):
            fetched.delete()
        with self.assertRaises(AuditImmutableError):
            AuditTrail.objects.filter(pk=self.entry.pk).update(record_id=6)
        with self.assertRaises(AuditImmutableError):
            AuditTrail.objects.filter(pk=self.entry.pk).delete()
        with self.assertRaises(AuditImmutableError):
            AuditTrail.objects.bulk_update([fetched], ["action"])
        self.entry.refresh_from_db()
        self.assertEqual((self.entry.action, self.entry.record_id), ("INCIDENT_SUBMITTED", 5))

    def test_sql_server_refuses_a_raw_update_even_when_the_application_is_bypassed(self):
        with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("UPDATE audit_audittrail SET record_id = 999 WHERE audit_id = %s", [self.entry.pk])
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.record_id, 5)

    def test_sql_server_refuses_a_raw_delete_even_when_the_application_is_bypassed(self):
        with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("DELETE FROM audit_audittrail WHERE audit_id = %s", [self.entry.pk])
        self.assertTrue(AuditTrail.objects.filter(pk=self.entry.pk).exists())

    def test_a_user_that_audit_entries_refer_to_cannot_be_deleted(self):
        with self.assertRaises(ProtectedError):
            self.reporter.delete()
