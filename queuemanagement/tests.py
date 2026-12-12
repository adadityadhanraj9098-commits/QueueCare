from urllib.parse import parse_qs, urlparse

from django.conf import settings
from django.core.cache import cache
from django.test import RequestFactory, TestCase, override_settings
from django.contrib.auth.models import User
from django.urls import reverse

from .models import PatientNotification, PatientProfile, PatientToken
from .views import custom_server_error


class QueueCareRoleTests(TestCase):
    def create_user(self, username, role, department=''):
        user = User.objects.create_user(username=username, password='Strong-pass-123')
        PatientProfile.objects.create(
            user=user,
            role=role,
            department=department,
            mobile='9876543210',
        )
        return user

    def create_token(self, department, status='Waiting', user=None, name='Test Patient'):
        return PatientToken.objects.create(
            department=department,
            status=status,
            user=user,
            patient_name=name,
            mobile='9876543210',
        )

    def test_login_redirects_each_role_to_its_dashboard(self):
        cases = (
            ('patient', 'Patient', '', 'patient_dashboard'),
            ('doctor', 'Doctor', 'Cardiology', 'doctor_dashboard'),
            ('receptionist', 'Receptionist', '', 'receptionist_dashboard'),
        )
        for username, role, department, dashboard in cases:
            with self.subTest(role=role):
                self.create_user(username, role, department)
                response = self.client.post(reverse('patient_login'), {
                    'username': username,
                    'password': 'Strong-pass-123',
                })
                self.assertRedirects(response, reverse(dashboard))
                self.client.logout()

    def test_patient_registration_creates_patient_profile(self):
        response = self.client.post(reverse('register_patient'), {
            'username': 'new-patient',
            'first_name': 'New',
            'last_name': 'Patient',
            'email': 'new-patient@example.com',
            'mobile': '9876543210',
            'password1': 'QueueCare-Strong-824!',
            'password2': 'QueueCare-Strong-824!',
        })

        self.assertRedirects(response, reverse('patient_login'))
        user = User.objects.get(username='new-patient')
        self.assertEqual(user.profile.role, 'Patient')
        self.assertEqual(user.profile.mobile, '9876543210')

    def test_patient_logout_requires_post_and_logs_out(self):
        patient = self.create_user('logout-patient', 'Patient')
        self.client.force_login(patient)

        get_response = self.client.get(reverse('patient_logout'))
        self.assertEqual(get_response.status_code, 405)

        response = self.client.post(reverse('patient_logout'))
        self.assertRedirects(response, reverse('home'))
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_patient_can_book_token_and_owns_its_history(self):
        patient = self.create_user('booking-patient', 'Patient')
        self.client.force_login(patient)

        response = self.client.post(reverse('book_token'), {
            'patient_name': 'Booking Patient',
            'mobile': '9876543210',
            'department': 'General Medicine',
        })

        self.assertEqual(response.status_code, 200)
        token = PatientToken.objects.get(user=patient)
        self.assertEqual(token.token_number, 1)
        self.assertEqual(token.status, 'Waiting')
        self.assertTrue(PatientNotification.objects.filter(
            user=patient,
            token=token,
            notification_type='Booked',
        ).exists())

    def test_public_walk_in_tracking_requires_signed_link(self):
        response = self.client.post(reverse('book_token'), {
            'patient_name': 'Walk-in Private Name',
            'mobile': '9876543210',
            'department': 'General Medicine',
        })
        self.assertEqual(response.status_code, 200)

        token = PatientToken.objects.get(patient_name='Walk-in Private Name')
        tracking_url = response.context['tracking_url']
        query = parse_qs(urlparse(tracking_url).query)
        self.assertIn('access_key', query)
        self.assertNotIn('token_number', query)

        private_lookup = self.client.get(reverse('track_token'), {
            'department': token.department,
            'token_number': token.token_number,
        })
        self.assertEqual(private_lookup.status_code, 404)

        signed_lookup = self.client.get(
            reverse('track_token'),
            {'access_key': query['access_key'][0]},
        )
        self.assertEqual(signed_lookup.status_code, 200)
        self.assertContains(signed_lookup, 'Hidden for privacy')
        self.assertNotContains(signed_lookup, 'Walk-in Private Name')

        tampered_lookup = self.client.get(
            reverse('track_token'),
            {'access_key': query['access_key'][0] + 'tampered'},
        )
        self.assertEqual(tampered_lookup.status_code, 404)

    def test_roles_cannot_open_another_role_dashboard(self):
        patient = self.create_user('patient', 'Patient')
        doctor = self.create_user('doctor', 'Doctor', 'Cardiology')
        receptionist = self.create_user('receptionist', 'Receptionist')

        self.client.force_login(patient)
        self.assertRedirects(
            self.client.get(reverse('doctor_dashboard')),
            reverse('patient_dashboard'),
        )
        self.assertRedirects(
            self.client.get(reverse('receptionist_dashboard')),
            reverse('patient_dashboard'),
        )

        self.client.force_login(doctor)
        self.assertRedirects(
            self.client.get(reverse('receptionist_dashboard')),
            reverse('doctor_dashboard'),
        )
        self.assertEqual(self.client.get(reverse('queue_dashboard')).status_code, 403)

        self.client.force_login(receptionist)
        self.assertRedirects(
            self.client.get(reverse('doctor_dashboard')),
            reverse('receptionist_dashboard'),
        )

    def test_doctor_is_limited_to_assigned_department(self):
        doctor = self.create_user('doctor', 'Doctor', 'Cardiology')
        cardiology = self.create_token('Cardiology', name='Cardiac Patient')
        self.create_token('Dermatology', name='Other Patient')
        self.client.force_login(doctor)

        response = self.client.get(reverse('doctor_dashboard'))
        self.assertContains(response, 'Cardiac Patient')
        self.assertNotContains(response, 'Other Patient')
        self.assertEqual(
            self.client.post(reverse('complete_patient', args=[cardiology.pk])).status_code,
            302,
        )

        other_department_token = PatientToken.objects.get(department='Dermatology')
        self.assertEqual(
            self.client.post(
                reverse('complete_patient', args=[other_department_token.pk])
            ).status_code,
            403,
        )

    def test_patient_tokens_and_notifications_are_private(self):
        owner = self.create_user('owner', 'Patient')
        other = self.create_user('other', 'Patient')
        owned_token = self.create_token('General Medicine', user=owner, name='Private Name')
        notification = PatientNotification.objects.create(
            user=owner,
            token=owned_token,
            notification_type='Booked',
            dedupe_key=f'token:{owned_token.pk}:booked',
            message='Private booking',
        )

        self.client.force_login(other)
        response = self.client.get(reverse('patient_dashboard'))
        self.assertNotContains(response, 'Private Name')
        self.assertNotContains(response, 'Private booking')
        self.assertEqual(
            self.client.post(
                reverse('mark_notification_read', args=[notification.pk])
            ).status_code,
            404,
        )
        self.assertEqual(notification.is_read, False)

        self.client.logout()
        response = self.client.get(reverse('track_token'), {
            'department': owned_token.department,
            'token_number': owned_token.token_number,
        })
        self.assertEqual(response.status_code, 404)

    def test_queue_position_uses_active_creation_order_not_token_number(self):
        first = self.create_token('General Medicine')
        skipped = self.create_token('General Medicine', status='Skipped')
        last = self.create_token('General Medicine')
        patient = self.create_user('queue-patient', 'Patient')
        last.user = patient
        last.save(update_fields=['user'])

        self.client.force_login(patient)
        response = self.client.get(reverse('patient_dashboard'))
        last_token = next(
            token for token in response.context['patient_tokens']
            if token.pk == last.pk
        )
        self.assertEqual(last_token.queue_position, 2)
        self.assertEqual(last_token.patients_ahead, 1)
        self.assertNotEqual(first.token_number, last.token_number)
        self.assertEqual(skipped.status, 'Skipped')

    def test_wait_estimate_includes_currently_serving_patient(self):
        self.create_token('Orthopedic', status='Serving')
        self.create_token('Orthopedic', status='Waiting')
        response = self.client.get(reverse('home'))
        orthopedic = next(
            row for row in response.context['department_stats']
            if row['name'] == 'Orthopedic'
        )
        self.assertEqual(orthopedic['estimated_wait'], 40)

    def test_receptionist_can_book_and_notifications_are_deduplicated(self):
        receptionist = self.create_user('desk', 'Receptionist')
        doctor = self.create_user('cardio-doctor', 'Doctor', 'Cardiology')
        patient = self.create_user('patient-account', 'Patient')
        self.client.force_login(receptionist)

        response = self.client.post(reverse('receptionist_book_token'), {
            'book-patient_account': str(patient.pk),
            'book-patient_name': '',
            'book-mobile': '',
            'book-department': 'Cardiology',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.url,
            f'{reverse("receptionist_dashboard")}?department=Cardiology',
        )
        token = PatientToken.objects.get(user=patient)
        self.assertEqual(token.user_id, patient.pk)
        self.assertEqual(token.token_number, 1)
        self.assertTrue(PatientNotification.objects.filter(
            user=patient,
            notification_type='Booked',
        ).exists())
        self.assertTrue(PatientNotification.objects.filter(
            user=doctor,
            notification_type='NewPatient',
        ).exists())
        self.assertTrue(PatientNotification.objects.filter(
            user=receptionist,
            notification_type='NewToken',
        ).exists())

        dashboard_response = self.client.get(response.url)
        self.assertContains(
            dashboard_response,
            f'linked to patient account @{patient.username}',
        )
        self.client.force_login(patient)
        patient_dashboard = self.client.get(reverse('patient_dashboard'))
        self.assertIn(token, patient_dashboard.context['patient_tokens'])

        self.client.force_login(receptionist)
        self.client.post(reverse('receptionist_book_token'), {
            'book-patient_account': str(patient.pk),
            'book-patient_name': '',
            'book-mobile': '',
            'book-department': 'Cardiology',
        })
        self.assertEqual(PatientToken.objects.filter(user=patient).count(), 2)
        self.assertEqual(PatientNotification.objects.filter(
            user=patient,
            notification_type='Booked',
        ).count(), 2)

    def test_receptionist_can_register_patient_account(self):
        receptionist = self.create_user('register-desk', 'Receptionist')
        self.client.force_login(receptionist)

        response = self.client.post(reverse('receptionist_register_patient'), {
            'register-username': 'assisted-patient',
            'register-first_name': 'Assisted',
            'register-last_name': 'Patient',
            'register-email': 'assisted@example.com',
            'register-mobile': '9876543210',
            'register-password1': 'QueueCare-Strong-824!',
            'register-password2': 'QueueCare-Strong-824!',
        })

        self.assertRedirects(response, reverse('receptionist_dashboard'))
        patient = User.objects.get(username='assisted-patient')
        self.assertEqual(patient.profile.role, 'Patient')
        self.assertEqual(patient.profile.mobile, '9876543210')

    def test_call_next_and_complete_preserve_one_serving_per_department(self):
        receptionist = self.create_user('front-desk', 'Receptionist')
        first = self.create_token('Pediatrics')
        self.create_token('Pediatrics')
        self.client.force_login(receptionist)

        response = self.client.post(reverse('call_next_patient'), {
            'department': 'Pediatrics',
        })
        self.assertEqual(response.status_code, 302)
        first.refresh_from_db()
        self.assertEqual(first.status, 'Serving')
        self.assertEqual(
            PatientToken.objects.filter(
                department='Pediatrics',
                status='Serving',
            ).count(),
            1,
        )
        response = self.client.post(reverse('complete_patient', args=[first.pk]))
        self.assertEqual(response.status_code, 302)
        first.refresh_from_db()
        self.assertEqual(first.status, 'Completed')
        self.assertTrue(PatientNotification.objects.filter(
            notification_type='Completed',
            token=first,
        ).exists())

    def test_notification_read_endpoints_only_change_current_users_rows(self):
        first_user = self.create_user('reader-one', 'Patient')
        second_user = self.create_user('reader-two', 'Patient')
        first_notice = PatientNotification.objects.create(
            user=first_user,
            notification_type='Booked',
            dedupe_key='notice-one',
            message='First',
        )
        second_notice = PatientNotification.objects.create(
            user=second_user,
            notification_type='Booked',
            dedupe_key='notice-two',
            message='Second',
        )
        self.client.force_login(first_user)
        self.client.post(reverse('mark_all_notifications_read'))
        first_notice.refresh_from_db()
        second_notice.refresh_from_db()
        self.assertTrue(first_notice.is_read)
        self.assertFalse(second_notice.is_read)

    def test_staff_live_updates_are_department_scoped_and_role_protected(self):
        doctor = self.create_user('live-doctor', 'Doctor', 'Orthopedic')
        self.create_token('Orthopedic', name='Orthopedic Queue Patient')
        self.create_token('Dermatology', name='Private Queue Patient')
        self.client.force_login(doctor)

        response = self.client.get(reverse('staff_live_updates'))
        self.assertEqual(response.status_code, 200)
        names = [token['patient_name'] for token in response.json()['tokens']]
        self.assertEqual(names, ['Orthopedic Queue Patient'])

        patient = self.create_user('live-patient', 'Patient')
        self.client.force_login(patient)
        self.assertEqual(self.client.get(reverse('staff_live_updates')).status_code, 403)

    def test_empty_queue_call_next_is_handled_without_creating_a_serving_token(self):
        receptionist = self.create_user('empty-queue-desk', 'Receptionist')
        self.client.force_login(receptionist)

        response = self.client.post(reverse('call_next_patient'), {
            'department': 'Dermatology',
        })

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            PatientToken.objects.filter(
                department='Dermatology',
                status='Serving',
            ).count(),
            0,
        )

    def test_waiting_token_can_be_cancelled_without_deleting_history(self):
        receptionist = self.create_user('cancel-desk', 'Receptionist')
        patient = self.create_user('cancelled-patient', 'Patient')
        token = self.create_token('Pediatrics', user=patient)
        self.client.force_login(receptionist)

        response = self.client.post(reverse('cancel_patient', args=[token.pk]))

        self.assertEqual(response.status_code, 302)
        token.refresh_from_db()
        self.assertEqual(token.status, 'Cancelled')
        self.assertTrue(PatientToken.objects.filter(pk=token.pk).exists())
        self.assertTrue(PatientNotification.objects.filter(
            user=patient,
            token=token,
            notification_type='Cancelled',
        ).exists())

    def test_serving_token_can_be_skipped_and_notified(self):
        doctor = self.create_user('skip-doctor', 'Doctor', 'Dermatology')
        patient = self.create_user('skip-patient', 'Patient')
        token = self.create_token('Dermatology', status='Serving', user=patient)
        self.client.force_login(doctor)

        response = self.client.post(reverse('skip_patient', args=[token.pk]))

        self.assertRedirects(response, reverse('doctor_dashboard'))
        token.refresh_from_db()
        self.assertEqual(token.status, 'Skipped')
        self.assertTrue(PatientNotification.objects.filter(
            user=patient,
            token=token,
            notification_type='Skipped',
        ).exists())

    def test_admin_queue_dashboard_renders_cancelled_history(self):
        admin = User.objects.create_superuser(
            username='queue-admin',
            email='admin@example.com',
            password='Strong-pass-123',
        )
        self.create_token('General Medicine', status='Cancelled')
        self.client.force_login(admin)

        response = self.client.get(reverse('queue_dashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Cancelled Tokens')
        self.assertEqual(response.context['cancelled_count'], 1)

    def test_doctor_can_toggle_own_availability_only(self):
        doctor = self.create_user('availability-doctor', 'Doctor', 'Cardiology')
        other_doctor = self.create_user('other-availability-doctor', 'Doctor', 'Pediatrics')
        self.client.force_login(doctor)

        response = self.client.post(reverse('toggle_doctor_availability'))

        self.assertRedirects(response, reverse('doctor_dashboard'))
        doctor.profile.refresh_from_db()
        other_doctor.profile.refresh_from_db()
        self.assertFalse(doctor.profile.is_available)
        self.assertTrue(other_doctor.profile.is_available)

        patient = self.create_user('availability-patient', 'Patient')
        self.client.force_login(patient)
        self.assertEqual(
            self.client.post(reverse('toggle_doctor_availability')).status_code,
            302,
        )
        doctor.profile.refresh_from_db()
        self.assertFalse(doctor.profile.is_available)

    def test_unavailable_doctor_cannot_call_next_patient(self):
        doctor = self.create_user('unavailable-doctor', 'Doctor', 'Cardiology')
        doctor.profile.is_available = False
        doctor.profile.save(update_fields=['is_available'])
        self.create_token('Cardiology')
        self.client.force_login(doctor)

        response = self.client.post(reverse('call_next_patient'))

        self.assertRedirects(response, reverse('doctor_dashboard'))
        self.assertEqual(
            PatientToken.objects.filter(
                department='Cardiology',
                status='Serving',
            ).count(),
            0,
        )

    def test_admin_analytics_and_daily_csv_report(self):
        admin = User.objects.create_superuser(
            username='analytics-admin',
            email='analytics@example.com',
            password='Strong-pass-123',
        )
        self.create_token('Cardiology', name='Analytics Patient')
        self.client.force_login(admin)

        response = self.client.get(reverse('admin_analytics'))
        self.assertEqual(response.status_code, 200)
        cardiology = next(
            row for row in response.context['department_stats']
            if row['department'] == 'Cardiology'
        )
        self.assertGreaterEqual(cardiology['total'], 1)

        report = self.client.get(reverse('daily_report_download'))
        self.assertEqual(report.status_code, 200)
        self.assertEqual(report['Content-Type'], 'text/csv; charset=utf-8')
        self.assertIn(b'Analytics Patient', report.content)

    def test_staff_admin_keeps_full_access_even_with_a_profile(self):
        admin = User.objects.create_user(
            username='staff-admin',
            password='Strong-pass-123',
            is_staff=True,
        )
        PatientProfile.objects.create(
            user=admin,
            role='Patient',
            mobile='9876543210',
        )
        self.client.force_login(admin)

        self.assertEqual(self.client.get(reverse('queue_dashboard')).status_code, 200)
        self.assertEqual(self.client.get(reverse('admin_analytics')).status_code, 200)

    def test_doctor_report_is_limited_to_assigned_department(self):
        doctor = self.create_user('report-doctor', 'Doctor', 'Cardiology')
        self.create_token('Cardiology', name='My Department Patient')
        self.create_token('Dermatology', name='Other Department Patient')
        self.client.force_login(doctor)

        report = self.client.get(
            reverse('daily_report_download'),
            {'department': 'Dermatology'},
        )

        self.assertEqual(report.status_code, 200)
        self.assertIn(b'My Department Patient', report.content)
        self.assertNotIn(b'Other Department Patient', report.content)

    def test_report_rejects_invalid_date_and_patient_access(self):
        receptionist = self.create_user('report-desk', 'Receptionist')
        self.client.force_login(receptionist)
        response = self.client.get(
            reverse('daily_report_download'),
            {'date': 'not-a-date'},
        )
        self.assertEqual(response.status_code, 400)

        patient = self.create_user('report-patient', 'Patient')
        self.client.force_login(patient)
        self.assertEqual(
            self.client.get(reverse('daily_report_download')).status_code,
            403,
        )

    def test_receptionist_invalid_booking_keeps_field_errors_visible(self):
        receptionist = self.create_user('validation-desk', 'Receptionist')
        self.client.force_login(receptionist)

        response = self.client.post(reverse('receptionist_book_token'), {
            'book-patient_account': 'walk_in',
            'book-patient_name': 'Invalid Mobile',
            'book-mobile': 'bad-number',
            'book-department': 'Pediatrics',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'valid 10-digit mobile number')

    @override_settings(DEBUG=False, ALLOWED_HOSTS=['testserver'])
    def test_custom_404_and_500_pages_render(self):
        response = self.client.get('/this-page-does-not-exist/')
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, '404', status_code=404)

        server_error = custom_server_error(RequestFactory().get('/'))
        self.assertEqual(server_error.status_code, 500)
        self.assertContains(server_error, 'Something went wrong', status_code=500)


class PublicBookingRateLimitTests(TestCase):
    booking_url = reverse('book_token')

    def setUp(self):
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)

    def create_user(self, username, role, department=''):
        user = User.objects.create_user(username=username, password='Strong-pass-123')
        PatientProfile.objects.create(
            user=user,
            role=role,
            department=department,
            mobile='9876543210',
        )
        return user

    def booking_payload(self, mobile, patient_name='Rate Limit Patient'):
        return {
            'patient_name': patient_name,
            'mobile': mobile,
            'department': 'General Medicine',
        }

    def test_under_limit_anonymous_booking_succeeds(self):
        response = self.client.post(
            self.booking_url,
            self.booking_payload('6000000001'),
            REMOTE_ADDR='192.0.2.1',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(PatientToken.objects.count(), 1)

    def test_anonymous_ip_limit_exceeded_and_denied_booking_has_no_side_effects(self):
        self.create_user('rate-limit-doctor', 'Doctor', 'General Medicine')
        self.create_user('rate-limit-receptionist', 'Receptionist')
        ip_address = '192.0.2.10'

        for index in range(settings.PUBLIC_BOOKING_ANONYMOUS_IP_LIMIT):
            response = self.client.post(
                self.booking_url,
                self.booking_payload('6{:09d}'.format(index)),
                REMOTE_ADDR=ip_address,
                HTTP_X_FORWARDED_FOR='198.51.100.{}'.format(index + 1),
            )
            self.assertEqual(response.status_code, 200)

        token_count = PatientToken.objects.count()
        notification_count = PatientNotification.objects.count()
        response = self.client.post(
            self.booking_url,
            self.booking_payload('6999999999', patient_name='Preserved Patient'),
            REMOTE_ADDR=ip_address,
            HTTP_X_FORWARDED_FOR='203.0.113.99',
        )

        self.assertEqual(response.status_code, 429)
        self.assertEqual(PatientToken.objects.count(), token_count)
        self.assertEqual(PatientNotification.objects.count(), notification_count)
        self.assertEqual(
            response.context['form']['patient_name'].value(),
            'Preserved Patient',
        )
        self.assertContains(
            response,
            'Too many booking attempts. Please wait before trying again.',
            status_code=429,
        )

    def test_anonymous_mobile_limit_exceeded_across_different_ips(self):
        mobile = '6888888888'
        for index in range(settings.PUBLIC_BOOKING_ANONYMOUS_MOBILE_LIMIT):
            response = self.client.post(
                self.booking_url,
                self.booking_payload(mobile),
                REMOTE_ADDR='192.0.2.{}'.format(index + 1),
            )
            self.assertEqual(response.status_code, 200)

        response = self.client.post(
            self.booking_url,
            self.booking_payload(mobile),
            REMOTE_ADDR='192.0.2.20',
        )

        self.assertEqual(response.status_code, 429)
        self.assertEqual(PatientToken.objects.count(), 3)

    def test_authenticated_patient_account_limit_exceeded(self):
        patient = self.create_user('rate-limited-patient', 'Patient')
        self.client.force_login(patient)

        for index in range(settings.PUBLIC_BOOKING_PATIENT_LIMIT):
            response = self.client.post(
                self.booking_url,
                self.booking_payload('7{:09d}'.format(index)),
            )
            self.assertEqual(response.status_code, 200)

        response = self.client.post(
            self.booking_url,
            self.booking_payload('7999999999'),
        )

        self.assertEqual(response.status_code, 429)
        self.assertEqual(PatientToken.objects.filter(user=patient).count(), 5)

    def test_rate_limited_patient_request_creates_no_token_or_notification(self):
        patient = self.create_user('rate-limit-side-effect-patient', 'Patient')
        self.client.force_login(patient)
        for index in range(settings.PUBLIC_BOOKING_PATIENT_LIMIT):
            self.client.post(
                self.booking_url,
                self.booking_payload('8{:09d}'.format(index)),
            )

        token_count = PatientToken.objects.filter(user=patient).count()
        notification_count = PatientNotification.objects.filter(
            user=patient
        ).count()
        response = self.client.post(
            self.booking_url,
            self.booking_payload('8999999999'),
        )

        self.assertEqual(response.status_code, 429)
        self.assertEqual(
            PatientToken.objects.filter(user=patient).count(),
            token_count,
        )
        self.assertEqual(
            PatientNotification.objects.filter(user=patient).count(),
            notification_count,
        )

    def test_invalid_form_does_not_consume_rate_limit_quota(self):
        for _ in range(
            settings.PUBLIC_BOOKING_ANONYMOUS_IP_LIMIT + 1
        ):
            response = self.client.post(
                self.booking_url,
                self.booking_payload('invalid-mobile'),
                REMOTE_ADDR='192.0.2.30',
            )
            self.assertEqual(response.status_code, 200)

        response = self.client.post(
            self.booking_url,
            self.booking_payload('6999999930'),
            REMOTE_ADDR='192.0.2.30',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(PatientToken.objects.count(), 1)

    def test_receptionist_booking_is_unaffected_by_public_ip_limit(self):
        ip_address = '192.0.2.40'
        for index in range(settings.PUBLIC_BOOKING_ANONYMOUS_IP_LIMIT):
            response = self.client.post(
                self.booking_url,
                self.booking_payload('6{:09d}'.format(index)),
                REMOTE_ADDR=ip_address,
            )
            self.assertEqual(response.status_code, 200)

        receptionist = self.create_user('rate-limit-desk', 'Receptionist')
        self.client.force_login(receptionist)
        response = self.client.post(
            reverse('receptionist_book_token'),
            {
                'book-patient_account': 'walk_in',
                'book-patient_name': 'Reception Walk-in',
                'book-mobile': '9876543210',
                'book-department': 'General Medicine',
            },
            REMOTE_ADDR=ip_address,
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            PatientToken.objects.filter(
                patient_name='Reception Walk-in',
            ).count(),
            1,
        )

    def test_cache_isolation_between_tests(self):
        cache.set('queuecare-rate-limit-test-isolation', 'stale')

        cache.clear()

        self.assertIsNone(
            cache.get('queuecare-rate-limit-test-isolation')
        )


class ReceptionistWalkInTrackingTests(TestCase):
    def setUp(self):
        self.receptionist = User.objects.create_user(
            username='walk-in-receptionist',
            password='Strong-pass-123',
        )
        PatientProfile.objects.create(
            user=self.receptionist,
            role='Receptionist',
            mobile='9876543210',
        )
        self.client.force_login(self.receptionist)

    def book_walk_in(self, name='WalkInPrivateName', mobile='9876543210'):
        response = self.client.post(reverse('receptionist_book_token'), {
            'book-patient_account': 'walk_in',
            'book-patient_name': name,
            'book-mobile': mobile,
            'book-department': 'Cardiology',
        })
        return response, PatientToken.objects.get(patient_name=name)

    def test_account_dropdown_and_walk_in_guidance_are_clear(self):
        patient = User.objects.create_user(
            username='anuj-existing',
            password='Strong-pass-123',
            first_name='Anuj',
            last_name='Kumar',
        )
        PatientProfile.objects.create(
            user=patient,
            role='Patient',
            mobile='9876543212',
        )

        response = self.client.get(reverse('receptionist_dashboard'))
        choices = list(
            response.context['booking_form']['patient_account'].field.choices
        )

        self.assertEqual(choices[0], ('', 'Select Patient Account'))
        self.assertEqual(choices[1], ('walk_in', 'Walk-in / No Account'))
        self.assertIn(
            (str(patient.pk), 'Anuj Kumar (@anuj-existing)'),
            choices,
        )
        self.assertContains(
            response,
            'This walk-in token will not be linked to an account or appear in any Patient Dashboard.',
        )

    def test_booking_requires_an_explicit_account_or_walk_in_choice(self):
        response = self.client.post(reverse('receptionist_book_token'), {
            'book-patient_account': '',
            'book-patient_name': 'Unlinked Patient',
            'book-mobile': '9876543214',
            'book-department': 'Cardiology',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            'Select a patient account or choose Walk-in / No Account.',
        )
        self.assertFalse(PatientToken.objects.exists())

    def test_receptionist_walk_in_success_returns_valid_signed_tracking_link(self):
        booking_response, token = self.book_walk_in()

        self.assertIsNone(token.user_id)
        self.assertEqual(booking_response.status_code, 302)
        self.assertEqual(
            urlparse(booking_response.url).path,
            reverse('receptionist_booking_success'),
        )
        success_query = parse_qs(urlparse(booking_response.url).query)
        self.assertIn('access_key', success_query)
        self.assertNotIn('token_number', success_query)
        self.assertNotIn('department', success_query)

        response = self.client.get(booking_response.url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'success.html')
        self.assertContains(response, 'Back to Receptionist Dashboard')
        tracking_url = response.context['tracking_url']
        query = parse_qs(urlparse(tracking_url).query)
        self.assertIn('access_key', query)
        self.assertNotIn('token_number', query)
        self.assertNotIn('department', query)

        tracking_response = self.client.get(
            reverse('track_token'),
            {'access_key': query['access_key'][0]},
        )
        self.assertEqual(tracking_response.status_code, 200)
        self.assertEqual(tracking_response.context['patient'].pk, token.pk)
        self.assertContains(tracking_response, 'Hidden for privacy')
        self.assertNotContains(tracking_response, token.patient_name)
        self.assertNotContains(tracking_response, token.mobile)

    def test_walk_in_token_is_not_shown_in_any_patient_dashboard(self):
        patient = User.objects.create_user(
            username='dashboard-patient',
            password='Strong-pass-123',
        )
        PatientProfile.objects.create(
            user=patient,
            role='Patient',
            mobile='9876543213',
        )
        _booking_response, token = self.book_walk_in()

        self.assertIsNone(token.user_id)
        self.client.force_login(patient)
        response = self.client.get(reverse('patient_dashboard'))

        self.assertNotIn(
            token.pk,
            {
                patient_token.pk
                for patient_token in response.context['patient_tokens']
            },
        )
        self.assertNotContains(response, token.patient_name)

    def test_receptionist_walk_in_tracking_rejects_tampered_signature(self):
        booking_response, _token = self.book_walk_in()
        response = self.client.get(booking_response.url)
        query = parse_qs(urlparse(response.context['tracking_url']).query)

        tampered_response = self.client.get(
            reverse('track_token'),
            {'access_key': query['access_key'][0] + 'tampered'},
        )

        self.assertEqual(tampered_response.status_code, 404)

    def test_signed_walk_in_link_cannot_be_retargeted_to_another_token(self):
        booking_response, first_token = self.book_walk_in(
            name='FirstWalkInPrivateName',
            mobile='9876543210',
        )
        success_response = self.client.get(booking_response.url)
        second_token = PatientToken.objects.create(
            patient_name='SecondWalkInPrivateName',
            mobile='9876543211',
            department=first_token.department,
        )
        query = parse_qs(
            urlparse(success_response.context['tracking_url']).query
        )

        tracking_response = self.client.get(
            reverse('track_token'),
            {
                'access_key': query['access_key'][0],
                'department': second_token.department,
                'token_number': second_token.token_number,
            },
        )

        self.assertEqual(tracking_response.status_code, 200)
        self.assertEqual(tracking_response.context['patient'].pk, first_token.pk)
        self.assertNotContains(tracking_response, second_token.patient_name)
        self.assertNotContains(tracking_response, second_token.mobile)

    def test_authenticated_patient_can_still_track_own_token(self):
        patient = User.objects.create_user(
            username='walk-in-tracking-patient',
            password='Strong-pass-123',
        )
        PatientProfile.objects.create(
            user=patient,
            role='Patient',
            mobile='9876543212',
        )
        token = PatientToken.objects.create(
            patient_name='AuthenticatedPatientName',
            mobile='9876543212',
            department='Cardiology',
            user=patient,
        )
        self.client.force_login(patient)

        response = self.client.get(
            reverse('track_token'),
            {
                'department': token.department,
                'token_number': token.token_number,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['patient'].pk, token.pk)
        self.assertContains(response, token.patient_name)
