from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import PatientProfile, PatientToken, QueueWaitTrainingRecord


class QueueWaitTrainingRecordTests(TestCase):
    def setUp(self):
        cache.clear()

    def create_user(self, username, role, department='', available=True):
        user = User.objects.create_user(
            username=username,
            password='Strong-pass-123',
        )
        PatientProfile.objects.create(
            user=user,
            role=role,
            department=department,
            is_available=available,
            mobile='9876543210',
        )
        return user

    def create_token(self, department, status='Waiting'):
        return PatientToken.objects.create(
            department=department,
            patient_name='Test Patient',
            mobile='9876543210',
            status=status,
        )

    def test_patient_booking_records_queue_features_and_local_booking_time(self):
        self.create_user('available-doctor', 'Doctor', 'Cardiology')
        self.create_user(
            'unavailable-doctor',
            'Doctor',
            'Cardiology',
            available=False,
        )
        self.create_token('Cardiology')
        self.create_token('Cardiology')
        self.create_token('Cardiology', status='Serving')
        self.create_token('Cardiology', status='Completed')
        patient = self.create_user('booking-patient', 'Patient')
        self.client.force_login(patient)

        response = self.client.post(reverse('book_token'), {
            'patient_name': 'Booking Patient',
            'mobile': '9876543210',
            'department': 'Cardiology',
        })

        self.assertEqual(response.status_code, 200)
        token = PatientToken.objects.get(user=patient)
        record = QueueWaitTrainingRecord.objects.get(token=token)
        local_booking_time = timezone.localtime(token.created_at)
        self.assertEqual(record.patients_ahead_at_booking, 2)
        self.assertEqual(record.serving_count_at_booking, 1)
        self.assertEqual(record.available_doctors_at_booking, 1)
        self.assertEqual(record.booking_hour, local_booking_time.hour)
        self.assertEqual(record.booking_weekday, local_booking_time.weekday())
        self.assertIsNone(record.first_served_at)
        self.assertIsNone(record.actual_wait_minutes)

    def test_receptionist_walk_in_booking_creates_training_record(self):
        receptionist = self.create_user('desk', 'Receptionist')
        self.client.force_login(receptionist)

        response = self.client.post(
            reverse('receptionist_book_token'),
            {
                'book-patient_account': 'walk_in',
                'book-patient_name': 'Walk-in Patient',
                'book-mobile': '9876543210',
                'book-department': 'Dermatology',
            },
        )

        self.assertEqual(response.status_code, 302)
        token = PatientToken.objects.get(patient_name='Walk-in Patient')
        self.assertIsNone(token.user_id)
        record = QueueWaitTrainingRecord.objects.get(token=token)
        self.assertEqual(record.patients_ahead_at_booking, 0)
        self.assertEqual(record.serving_count_at_booking, 0)

    def test_receptionist_account_booking_creates_linked_training_record(self):
        receptionist = self.create_user('linked-desk', 'Receptionist')
        patient = self.create_user('linked-patient', 'Patient')
        self.client.force_login(receptionist)

        response = self.client.post(
            reverse('receptionist_book_token'),
            {
                'book-patient_account': str(patient.pk),
                'book-patient_name': '',
                'book-mobile': '',
                'book-department': 'Pediatrics',
            },
        )

        self.assertEqual(response.status_code, 302)
        token = PatientToken.objects.get(user=patient)
        self.assertTrue(
            QueueWaitTrainingRecord.objects.filter(token=token).exists()
        )

    def test_first_serving_transition_records_wait_once(self):
        doctor = self.create_user('doctor', 'Doctor', 'Orthopedic')
        token = self.create_token('Orthopedic')
        record = QueueWaitTrainingRecord.objects.get(token=token)
        first_served_at = token.created_at + timedelta(
            minutes=37,
            seconds=30,
        )
        self.client.force_login(doctor)

        with patch(
            'queuemanagement.signals.timezone.now',
            return_value=first_served_at,
        ):
            response = self.client.post(reverse('call_next_patient'))

        self.assertRedirects(response, reverse('doctor_dashboard'))
        token.refresh_from_db()
        record.refresh_from_db()
        self.assertEqual(token.status, 'Serving')
        self.assertEqual(record.first_served_at, first_served_at)
        self.assertEqual(record.actual_wait_minutes, Decimal('37.50'))

        token.status = 'Completed'
        token.save(update_fields=['status'])
        token.status = 'Waiting'
        token.save(update_fields=['status'])
        second_served_at = first_served_at + timedelta(minutes=12)
        with patch(
            'queuemanagement.signals.timezone.now',
            return_value=second_served_at,
        ):
            response = self.client.post(reverse('call_next_patient'))

        self.assertRedirects(response, reverse('doctor_dashboard'))
        record.refresh_from_db()
        self.assertEqual(record.first_served_at, first_served_at)
        self.assertEqual(record.actual_wait_minutes, Decimal('37.50'))

    def test_receptionist_and_admin_call_next_record_first_serving(self):
        receptionist = self.create_user('queue-desk', 'Receptionist')
        admin = User.objects.create_superuser(
            username='queue-admin',
            email='queue-admin@example.com',
            password='Strong-pass-123',
        )
        receptionist_token = self.create_token('Dermatology')
        admin_token = self.create_token('Pediatrics')

        self.client.force_login(receptionist)
        response = self.client.post(reverse('call_next_patient'), {
            'department': 'Dermatology',
        })
        self.assertEqual(response.status_code, 302)
        receptionist_record = QueueWaitTrainingRecord.objects.get(
            token=receptionist_token
        )
        self.assertIsNotNone(receptionist_record.first_served_at)
        self.assertIsNotNone(receptionist_record.actual_wait_minutes)

        self.client.force_login(admin)
        response = self.client.post(
            f'{reverse("queue_dashboard")}?department=Pediatrics'
        )
        self.assertEqual(response.status_code, 302)
        admin_record = QueueWaitTrainingRecord.objects.get(token=admin_token)
        self.assertIsNotNone(admin_record.first_served_at)
        self.assertIsNotNone(admin_record.actual_wait_minutes)
