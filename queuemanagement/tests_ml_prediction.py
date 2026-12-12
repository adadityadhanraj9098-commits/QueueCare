from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .ml_service import (
    FEATURE_COLUMNS,
    FIXED_FALLBACK_SOURCE,
    RANDOM_FOREST_SOURCE,
    _load_model,
    predict_waiting_time,
)
from .models import PatientProfile, PatientToken, QueueWaitTrainingRecord
from .views import _token_tracking_access_key


class QueueWaitPredictionServiceTests(TestCase):
    def setUp(self):
        self.record = SimpleNamespace(
            token=SimpleNamespace(department='Cardiology'),
            booking_hour=10,
            booking_weekday=1,
            patients_ahead_at_booking=5,
            serving_count_at_booking=1,
            available_doctors_at_booking=2,
        )

    def test_prediction_maps_exact_features_and_clamps_negative_output(self):
        model = MagicMock()
        model.predict.return_value = [-4.25]

        with patch(
            'queuemanagement.ml_service._load_model',
            return_value=model,
        ):
            prediction, source = predict_waiting_time(self.record)

        self.assertEqual(prediction, Decimal('0.00'))
        self.assertEqual(source, RANDOM_FOREST_SOURCE)
        features = model.predict.call_args.args[0]
        self.assertEqual(tuple(features.columns), FEATURE_COLUMNS)
        self.assertEqual(features.iloc[0].to_dict(), {
            'department': 'Cardiology',
            'booking_hour': 10,
            'booking_weekday': 1,
            'patients_ahead': 5,
            'serving_count': 1,
            'available_doctors': 2,
        })

    def test_valid_model_prediction_is_returned_in_minutes(self):
        model = MagicMock()
        model.predict.return_value = [42.5]
        with patch(
            'queuemanagement.ml_service._load_model',
            return_value=model,
        ):
            prediction, source = predict_waiting_time(self.record)

        self.assertEqual(prediction, Decimal('42.50'))
        self.assertEqual(source, RANDOM_FOREST_SOURCE)

    def test_model_unavailable_uses_nonnegative_fixed_fallback(self):
        with patch(
            'queuemanagement.ml_service._load_model',
            return_value=None,
        ):
            prediction, source = predict_waiting_time(self.record)

        self.assertEqual(prediction, Decimal('120.00'))
        self.assertEqual(source, FIXED_FALLBACK_SOURCE)
        self.assertGreaterEqual(prediction, 0)

    def test_missing_model_file_is_cached_as_unavailable(self):
        _load_model.cache_clear()
        try:
            with patch(
                'queuemanagement.ml_service.MODEL_PATH',
                SimpleNamespace(is_file=lambda: False),
            ):
                self.assertIsNone(_load_model())
            prediction, source = predict_waiting_time(self.record)
            self.assertEqual(prediction, Decimal('120.00'))
            self.assertEqual(source, FIXED_FALLBACK_SOURCE)
        finally:
            _load_model.cache_clear()

    def test_corrupt_model_falls_back_without_propagating_load_error(self):
        import joblib

        _load_model.cache_clear()
        try:
            with patch.object(
                joblib,
                'load',
                side_effect=ValueError('corrupt model'),
            ):
                self.assertIsNone(_load_model())
            prediction, source = predict_waiting_time(self.record)
            self.assertEqual(prediction, Decimal('120.00'))
            self.assertEqual(source, FIXED_FALLBACK_SOURCE)
        finally:
            _load_model.cache_clear()

    def test_untrusted_model_checksum_is_rejected_before_deserialization(self):
        import joblib

        _load_model.cache_clear()
        try:
            with patch(
                'queuemanagement.ml_service.MODEL_SHA256',
                '0' * 64,
            ), patch.object(joblib, 'load') as load_model:
                self.assertIsNone(_load_model())
            load_model.assert_not_called()
        finally:
            _load_model.cache_clear()

    def test_prediction_exception_uses_fixed_fallback(self):
        model = MagicMock()
        model.predict.side_effect = ValueError('invalid model output')
        with patch(
            'queuemanagement.ml_service._load_model',
            return_value=model,
        ):
            prediction, source = predict_waiting_time(self.record)

        self.assertEqual(prediction, Decimal('120.00'))
        self.assertEqual(source, FIXED_FALLBACK_SOURCE)


class QueueWaitPredictionIntegrationTests(TestCase):
    def setUp(self):
        self.patient = User.objects.create_user(
            username='ml-patient',
            password='Strong-pass-123',
        )
        PatientProfile.objects.create(
            user=self.patient,
            role='Patient',
            mobile='9876543210',
        )
        self.prediction = Decimal('18.25')
        self.source = RANDOM_FOREST_SOURCE

    def create_token(self, user=None, name='Private ML Patient'):
        with patch(
            'queuemanagement.signals.predict_waiting_time',
            return_value=(self.prediction, self.source),
        ):
            token = PatientToken.objects.create(
                department='Cardiology',
                patient_name=name,
                mobile='9876543210',
                user=user,
            )
        return token

    def test_booking_persists_model_prediction(self):
        self.client.force_login(self.patient)
        with patch(
            'queuemanagement.signals.predict_waiting_time',
            return_value=(self.prediction, self.source),
        ):
            response = self.client.post(reverse('book_token'), {
                'patient_name': 'ML Patient',
                'mobile': '9876543210',
                'department': 'Cardiology',
            })

        self.assertEqual(response.status_code, 200)
        token = PatientToken.objects.get(user=self.patient)
        record = QueueWaitTrainingRecord.objects.get(token=token)
        self.assertEqual(record.predicted_wait_minutes, self.prediction)
        self.assertEqual(record.prediction_source, RANDOM_FOREST_SOURCE)

    def test_patient_dashboard_displays_saved_prediction_and_source(self):
        token = self.create_token(user=self.patient)
        self.client.force_login(self.patient)

        response = self.client.get(reverse('patient_dashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Predicted Waiting Time')
        self.assertContains(response, '18.25')
        self.assertContains(response, 'Random Forest prediction')

    def test_dashboard_uses_fixed_fallback_for_tokens_without_training_records(self):
        token = self.create_token(user=self.patient)
        QueueWaitTrainingRecord.objects.filter(token=token).delete()
        self.client.force_login(self.patient)

        response = self.client.get(reverse('patient_dashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Predicted Waiting Time')
        self.assertContains(response, 'Fixed estimate fallback')

    def test_tracking_page_displays_prediction_without_walk_in_pii(self):
        token = self.create_token(name='Private Walk-in ML Patient')

        response = self.client.get(reverse('track_token'), {
            'access_key': _token_tracking_access_key(token),
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Predicted Waiting Time')
        self.assertContains(response, '18.25')
        self.assertContains(response, 'Random Forest prediction')
        self.assertNotContains(response, 'Private Walk-in ML Patient')
        self.assertNotContains(response, '9876543210')

    def test_dashboard_live_updates_return_saved_prediction(self):
        token = self.create_token(user=self.patient)
        self.client.force_login(self.patient)

        response = self.client.get(reverse('live_queue_updates'))

        self.assertEqual(response.status_code, 200)
        token_data = next(
            item for item in response.json()['tokens']
            if item['id'] == token.pk
        )
        self.assertEqual(token_data['predicted_wait_minutes'], '18.25')
        self.assertEqual(
            token_data['prediction_source'],
            RANDOM_FOREST_SOURCE,
        )

    def test_walk_in_booking_falls_back_and_remains_trackable(self):
        receptionist = User.objects.create_user(
            username='ml-receptionist',
            password='Strong-pass-123',
        )
        PatientProfile.objects.create(
            user=receptionist,
            role='Receptionist',
        )
        self.client.force_login(receptionist)
        with patch(
            'queuemanagement.signals.predict_waiting_time',
            return_value=(Decimal('0.00'), FIXED_FALLBACK_SOURCE),
        ):
            response = self.client.post(
                reverse('receptionist_book_token'),
                {
                    'book-patient_account': 'walk_in',
                    'book-patient_name': 'Fallback Walk-in',
                    'book-mobile': '9876543210',
                    'book-department': 'Dermatology',
                },
            )

        self.assertEqual(response.status_code, 302)
        token = PatientToken.objects.get(patient_name='Fallback Walk-in')
        record = QueueWaitTrainingRecord.objects.get(token=token)
        self.assertIsNone(token.user_id)
        self.assertEqual(record.prediction_source, FIXED_FALLBACK_SOURCE)
        self.client.logout()
        tracking = self.client.get(reverse('track_token'), {
            'access_key': _token_tracking_access_key(token),
        })
        self.assertEqual(tracking.status_code, 200)
        self.assertContains(tracking, 'Fixed estimate fallback')

    def test_first_call_target_remains_separate_from_saved_prediction(self):
        token = self.create_token(user=self.patient)
        record = QueueWaitTrainingRecord.objects.get(token=token)
        original_prediction = record.predicted_wait_minutes
        original_source = record.prediction_source

        self.assertIsNone(record.actual_wait_minutes)
        token.status = 'Serving'
        token.save(update_fields=['status'])
        record.refresh_from_db()

        self.assertIsNotNone(record.actual_wait_minutes)
        self.assertEqual(record.predicted_wait_minutes, original_prediction)
        self.assertEqual(record.prediction_source, original_source)
