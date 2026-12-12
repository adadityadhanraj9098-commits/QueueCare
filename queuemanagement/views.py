import csv
import re
from functools import wraps
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core import signing
from django.db import IntegrityError, OperationalError, transaction
from django.db.models import Q
from django.http import Http404, HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.crypto import salted_hmac
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST

from .forms import (
    PatientProfileForm,
    PatientRegistrationForm,
    PatientTokenForm,
    ReceptionistBookingForm,
)
from .models import (
    PatientNotification,
    PatientProfile,
    PatientToken,
    QueueWaitTrainingRecord,
)


AVERAGE_CONSULTATION_MINUTES = 20
PUBLIC_TOKEN_TRACKING_SALT = 'queuemanagement.public-token-tracking'


def _profile_for(user):
    return getattr(user, 'profile', None)


def _is_admin(user):
    return user.is_staff


def _role_dashboard_name(user):
    profile = _profile_for(user)
    if _is_admin(user):
        return 'queue_dashboard'
    if profile is None:
        return 'home'
    return {
        'Patient': 'patient_dashboard',
        'Doctor': 'doctor_dashboard',
        'Receptionist': 'receptionist_dashboard',
    }.get(profile.role, 'home')


def _role_required(role):
    def decorator(view_func):
        @login_required
        @wraps(view_func)
        def wrapped(request, *args, **kwargs):
            profile = _profile_for(request.user)
            if profile is None or profile.role != role:
                messages.error(request, 'You do not have permission to access that page.')
                return redirect(_role_dashboard_name(request.user))
            return view_func(request, *args, **kwargs)
        return wrapped
    return decorator


def _notify(user, notification_type, message, dedupe_key, token=None):
    if user is None:
        return
    PatientNotification.objects.get_or_create(
        user=user,
        dedupe_key=dedupe_key,
        defaults={
            'token': token,
            'notification_type': notification_type,
            'message': message,
        },
    )


def _notify_role(role, notification_type, message, dedupe_key, token=None,
                 department=None):
    profiles = PatientProfile.objects.filter(role=role).select_related('user')
    if department:
        profiles = profiles.filter(department=department)
    for profile in profiles.iterator():
        _notify(
            profile.user,
            notification_type,
            message,
            dedupe_key,
            token,
        )


def _notify_booking(token):
    if token.user_id:
        _notify(
            token.user,
            'Booked',
            f'Token #{token.token_number} has been booked successfully.',
            f'token:{token.pk}:booked',
            token,
        )
    _notify_role(
        'Doctor',
        'NewPatient',
        f'New patient added to the {token.department} queue (token #{token.token_number}).',
        f'token:{token.pk}:doctor-new-patient',
        token,
        department=token.department,
    )
    _notify_role(
        'Receptionist',
        'NewToken',
        f'Token #{token.token_number} booked for {token.department}.',
        f'token:{token.pk}:receptionist-new-token',
        token,
    )


def _consume_rate_limit(key, limit, window):
    for _ in range(3):
        if cache.add(key, 1, timeout=window):
            return True
        try:
            count = cache.incr(key)
        except ValueError:
            continue
        return count <= limit
    raise RuntimeError('Could not initialize the public booking rate limit.')


def _rate_limit_identifier(scope, value):
    return salted_hmac(
        f'queuemanagement.public-booking-rate-limit.{scope}',
        value,
        secret=settings.SECRET_KEY,
        algorithm='sha256',
    ).hexdigest()


def _public_booking_rate_limited(request, mobile):
    if request.user.is_authenticated:
        if _is_admin(request.user):
            return False
        key = f'public-booking:patient:{request.user.pk}'
        return not _consume_rate_limit(
            key,
            settings.PUBLIC_BOOKING_PATIENT_LIMIT,
            settings.PUBLIC_BOOKING_PATIENT_WINDOW,
        )

    remote_addr = request.META.get('REMOTE_ADDR', '')
    ip_key = 'public-booking:ip:{}'.format(
        _rate_limit_identifier('ip', remote_addr)
    )
    mobile_key = 'public-booking:mobile:{}'.format(
        _rate_limit_identifier('mobile', mobile)
    )
    ip_allowed = _consume_rate_limit(
        ip_key,
        settings.PUBLIC_BOOKING_ANONYMOUS_IP_LIMIT,
        settings.PUBLIC_BOOKING_ANONYMOUS_IP_WINDOW,
    )
    mobile_allowed = _consume_rate_limit(
        mobile_key,
        settings.PUBLIC_BOOKING_ANONYMOUS_MOBILE_LIMIT,
        settings.PUBLIC_BOOKING_ANONYMOUS_MOBILE_WINDOW,
    )
    return not (ip_allowed and mobile_allowed)


def _notify_status_change(token):
    if token.status in ('Serving', 'Completed', 'Skipped', 'Cancelled'):
        _notify(
            token.user,
            token.status,
            {
                'Serving': 'Your turn is now. Please proceed to the department.',
                'Completed': 'Your appointment has been completed.',
                'Skipped': 'Your token was skipped. Please contact hospital staff.',
                'Cancelled': 'Your token was cancelled. Please contact hospital staff if you need assistance.',
            }[token.status],
            f'token:{token.pk}:status:{token.status}',
            token,
        )
    if token.status in ('Completed', 'Skipped', 'Cancelled'):
        _notify_role(
            'Receptionist',
            token.status,
            f'Token #{token.token_number} in {token.department} was {token.status.lower()}.',
            f'token:{token.pk}:receptionist-status:{token.status}',
            token,
        )
    _notify_role(
        'Doctor',
        'QueueUpdated',
        f'The {token.department} queue was updated for token #{token.token_number}.',
        f'token:{token.pk}:doctor-status:{token.status}',
        token,
        department=token.department,
    )


def _department_stats():
    stats = []
    waiting_total = 0
    serving_total = 0
    for value, label in PatientToken.DEPARTMENT_CHOICES:
        department_tokens = PatientToken.objects.filter(department=value)
        waiting = department_tokens.filter(status='Waiting').count()
        serving_count = department_tokens.filter(status='Serving').count()
        serving = department_tokens.filter(status='Serving').order_by(
            'created_at', 'pk'
        ).first()
        stats.append({
            'name': label,
            'serving_patient': serving,
            'waiting_count': waiting,
            'serving_count': serving_count,
            'estimated_wait': (
                waiting + serving_count
            ) * AVERAGE_CONSULTATION_MINUTES,
        })
        waiting_total += waiting
        serving_total += serving_count
    return stats, waiting_total, serving_total


def home(request):
    department_stats, total_waiting, total_serving = _department_stats()
    return render(request, 'home.html', {
        'department_stats': department_stats,
        'total_waiting': total_waiting,
        'total_serving': total_serving,
    })


def custom_not_found(request, exception):
    return render(request, '404.html', status=404)


def custom_server_error(request):
    return render(request, '500.html', status=500)


def register_patient(request):
    if request.user.is_authenticated:
        return redirect('role_dashboard')

    if request.method == 'POST':
        form = PatientRegistrationForm(request.POST)
        if form.is_valid():
            with transaction.atomic():
                user = form.save()
                PatientProfile.objects.create(
                    user=user,
                    mobile=form.cleaned_data['mobile'],
                    role='Patient',
                )
            messages.success(request, 'Registration successful. You can now log in.')
            return redirect('patient_login')
    else:
        form = PatientRegistrationForm()
    return render(request, 'register.html', {'form': form})


def patient_login(request):
    if request.method == 'POST':
        user = authenticate(
            request,
            username=request.POST.get('username', ''),
            password=request.POST.get('password', ''),
        )
        if user is None:
            messages.error(request, 'Invalid username or password.')
        elif _profile_for(user) is None and not _is_admin(user):
            messages.error(request, 'This account has no assigned QueueCare role.')
        else:
            login(request, user)
            messages.success(request, 'Login successful.')
            return redirect(_role_dashboard_name(user))
    return render(request, 'login.html')


@login_required
def role_dashboard(request):
    destination = _role_dashboard_name(request.user)
    if destination == 'home':
        messages.error(request, 'This account has no assigned QueueCare role.')
    return redirect(destination)


@login_required
@require_POST
def patient_logout(request):
    logout(request)
    messages.success(request, 'You have been logged out successfully.')
    return redirect('home')


def _queue_position(token):
    if token.status != 'Waiting':
        if token.status == 'Serving':
            return 0, 0, 0
        return None, None, None

    earlier_waiting = PatientToken.objects.filter(
        department=token.department,
        status='Waiting',
    ).filter(
        Q(created_at__lt=token.created_at) |
        Q(created_at=token.created_at, pk__lt=token.pk)
    ).count()
    serving_count = PatientToken.objects.filter(
        department=token.department,
        status='Serving',
    ).count()
    ahead = earlier_waiting + serving_count
    return (
        ahead + 1,
        ahead,
        ahead * AVERAGE_CONSULTATION_MINUTES,
    )


def _patient_tokens_for_dashboard(user):
    tokens = PatientToken.objects.filter(user=user).order_by('-created_at', '-pk')
    for token in tokens:
        token.queue_position, token.patients_ahead, token.estimated_wait = (
            _queue_position(token)
        )
        token.predicted_wait_minutes, token.prediction_source = (
            _saved_wait_prediction(token, token.estimated_wait)
        )
    return tokens


@_role_required('Patient')
def patient_dashboard(request):
    notifications = PatientNotification.objects.filter(
        user=request.user
    )[:30]
    return render(request, 'patient_dashboard.html', {
        'profile': request.user.profile,
        'patient_tokens': _patient_tokens_for_dashboard(request.user),
        'notifications': notifications,
        'unread_count': PatientNotification.objects.filter(
            user=request.user,
            is_read=False,
        ).count(),
    })


def _serialize_notifications(user):
    notifications = PatientNotification.objects.filter(user=user)
    unread_count = notifications.filter(is_read=False).count()
    return [
        {
            'id': notification.pk,
            'message': notification.message,
            'type': notification.notification_type,
            'is_read': notification.is_read,
            'created_at': timezone.localtime(
                notification.created_at
            ).strftime('%d %b %Y, %I:%M %p'),
        }
        for notification in notifications[:30]
    ], unread_count


@login_required
def notification_updates(request):
    notifications, unread_count = _serialize_notifications(request.user)
    return JsonResponse({
        'notifications': notifications,
        'unread_count': unread_count,
    })


@login_required
def staff_live_updates(request):
    profile = _profile_for(request.user)
    if _is_admin(request.user):
        department = request.GET.get('department', '')
        if department and not _valid_department(department):
            return JsonResponse({'error': 'Invalid department.'}, status=400)
        tokens = PatientToken.objects.filter(
            department=department
        ) if department else PatientToken.objects.all()
    elif profile and profile.role == 'Doctor':
        department = profile.department
        if not department:
            return JsonResponse({'error': 'No department assigned.'}, status=403)
        tokens = PatientToken.objects.filter(department=department)
    elif profile and profile.role == 'Receptionist':
        department = request.GET.get('department', '')
        if department and not _valid_department(department):
            return JsonResponse({'error': 'Invalid department.'}, status=400)
        tokens = PatientToken.objects.all()
        if department:
            tokens = tokens.filter(department=department)
    else:
        return JsonResponse({'error': 'Access denied.'}, status=403)

    count_tokens = tokens
    if profile and profile.role == 'Receptionist':
        count_tokens = PatientToken.objects.all()
    today_tokens = count_tokens.filter(created_at__date=timezone.localdate())
    counts = {
        'total_today': today_tokens.count(),
        'waiting_count': today_tokens.filter(status='Waiting').count(),
        'serving_count': today_tokens.filter(status='Serving').count(),
        'completed_count': today_tokens.filter(status='Completed').count(),
    }

    active_tokens = tokens
    if not profile or profile.role != 'Receptionist':
        active_tokens = active_tokens.filter(status__in=['Waiting', 'Serving'])
    search_query = request.GET.get('search', '').strip()
    if search_query and profile and profile.role in ('Receptionist',):
        match = Q(patient_name__icontains=search_query) | Q(mobile__icontains=search_query)
        if search_query.isdigit():
            match |= Q(token_number=int(search_query))
        active_tokens = active_tokens.filter(match)
    token_data = [
        {
            'id': token.pk,
            'patient_name': token.patient_name,
            'mobile': token.mobile,
            'token_number': token.token_number,
            'department': token.department,
            'status': token.status,
            'created_at': timezone.localtime(token.created_at).strftime('%d %b, %I:%M %p'),
            'waiting_minutes': int(
                (timezone.now() - token.created_at).total_seconds() // 60
            ),
        }
        for token in active_tokens.order_by('created_at', 'pk')[:100]
    ]
    notifications, unread_count = _serialize_notifications(request.user)
    return JsonResponse({
        **counts,
        'tokens': token_data,
        'notifications': notifications,
        'unread_count': unread_count,
    })


@login_required
@require_POST
def mark_notification_read(request, notification_id):
    notification = get_object_or_404(
        PatientNotification,
        pk=notification_id,
        user=request.user,
    )
    if not notification.is_read:
        notification.is_read = True
        notification.save(update_fields=['is_read'])
    return JsonResponse({'success': True})


@login_required
@require_POST
def mark_all_notifications_read(request):
    PatientNotification.objects.filter(
        user=request.user,
        is_read=False,
    ).update(is_read=True)
    return JsonResponse({'success': True})


@_role_required('Patient')
def live_queue_updates(request):
    patient_tokens = PatientToken.objects.filter(
        user=request.user
    ).order_by('-created_at', '-pk')
    tokens_data = []
    for token in patient_tokens:
        position, ahead, wait = _queue_position(token)
        if token.status == 'Waiting' and position is not None and position <= 2:
            _notify(
                request.user,
                'Approaching',
                'Your turn is approaching. Please be ready.',
                f'token:{token.pk}:approaching',
                token,
            )
        predicted_wait, prediction_source = _saved_wait_prediction(
            token,
            wait,
        )
        tokens_data.append({
            'id': token.pk,
            'status': token.status,
            'queue_position': position,
            'patients_ahead': ahead,
            'predicted_wait_minutes': predicted_wait,
            'prediction_source': prediction_source,
        })
    notifications, unread_count = _serialize_notifications(request.user)
    return JsonResponse({
        'tokens': tokens_data,
        'notifications': notifications,
        'unread_count': unread_count,
    })


@_role_required('Patient')
def edit_profile(request):
    profile = request.user.profile
    if request.method == 'POST':
        form = PatientProfileForm(request.POST, instance=profile)
        if form.is_valid():
            with transaction.atomic():
                form.save()
                request.user.first_name = form.cleaned_data['first_name']
                request.user.last_name = form.cleaned_data['last_name']
                request.user.email = form.cleaned_data['email']
                request.user.save(update_fields=[
                    'first_name', 'last_name', 'email'
                ])
            messages.success(request, 'Profile updated successfully.')
            return redirect('patient_dashboard')
    else:
        form = PatientProfileForm(
            instance=profile,
            initial={
                'first_name': request.user.first_name,
                'last_name': request.user.last_name,
                'email': request.user.email,
            },
        )
    return render(request, 'edit_profile.html', {'form': form})


def book_token(request):
    if request.user.is_authenticated:
        profile = _profile_for(request.user)
        if not _is_admin(request.user) and (
            profile is None or profile.role != 'Patient'
        ):
            messages.error(request, 'Only patients can book tokens here.')
            return redirect('role_dashboard')

    if request.method == 'POST':
        form = PatientTokenForm(request.POST)
        if form.is_valid():
            if _public_booking_rate_limited(
                request,
                form.cleaned_data['mobile'],
            ):
                form.add_error(
                    None,
                    'Too many booking attempts. Please wait before trying again.',
                )
                return render(
                    request,
                    'book_token.html',
                    {'form': form},
                    status=429,
                )
            try:
                with transaction.atomic():
                    token = form.save(commit=False)
                    if request.user.is_authenticated and not _is_admin(request.user):
                        token.user = request.user
                    token.save()
                    _notify_booking(token)
            except (IntegrityError, OperationalError):
                messages.error(
                    request,
                    'The token could not be booked because the queue changed. Please try again.',
                )
            else:
                messages.success(request, 'Your token has been booked.')
                return render(request, 'success.html', {
                    'patient': token,
                    'tracking_url': _token_tracking_url(token),
                })
    else:
        form = PatientTokenForm()
    return render(request, 'book_token.html', {'form': form})


def _valid_department(department):
    return department in {value for value, _label in PatientToken.DEPARTMENT_CHOICES}


def _token_tracking_url(token):
    if token.user_id is None:
        query = {
            'access_key': _token_tracking_access_key(token),
        }
    else:
        query = {
            'department': token.department,
            'token_number': token.token_number,
        }
    return f'{reverse("track_token")}?{urlencode(query)}'


def _token_tracking_access_key(token):
    return signing.dumps(
        token.pk,
        salt=PUBLIC_TOKEN_TRACKING_SALT,
    )


def _walk_in_token_from_access_key(access_key):
    try:
        token_id = signing.loads(
            access_key,
            salt=PUBLIC_TOKEN_TRACKING_SALT,
        )
    except signing.BadSignature:
        raise Http404
    if type(token_id) is not int:
        raise Http404
    return get_object_or_404(
        PatientToken,
        pk=token_id,
        user__isnull=True,
    )


def _saved_wait_prediction(token, fixed_fallback):
    record = QueueWaitTrainingRecord.objects.filter(token=token).first()
    if record and record.predicted_wait_minutes is not None:
        return record.predicted_wait_minutes, record.prediction_source
    return fixed_fallback, 'fixed_fallback'


def _queue_url(department):
    return f'{reverse("queue_dashboard")}?department={department}'


def _perform_call_next(department):
    try:
        with transaction.atomic():
            if PatientToken.objects.select_for_update().filter(
                department=department,
                status='Serving',
            ).exists():
                return False, 'Complete the currently serving patient before calling the next patient.'
            token = PatientToken.objects.select_for_update().filter(
                department=department,
                status='Waiting',
            ).order_by('created_at', 'pk').first()
            if token is None:
                return False, 'There are no waiting patients in this department.'
            token.status = 'Serving'
            token.save(update_fields=['status'])
            _notify_status_change(token)
    except (IntegrityError, OperationalError):
        return False, 'The queue changed while processing. Refresh and try again.'
    return True, f'Token #{token.token_number} is now being served.'


@login_required
@require_POST
def call_next_patient(request):
    profile = _profile_for(request.user)
    if _is_admin(request.user):
        department = request.POST.get('department', '')
    elif profile and profile.role == 'Doctor':
        if not profile.is_available:
            messages.warning(request, 'Set your status to available before calling the next patient.')
            return redirect('doctor_dashboard')
        department = profile.department
    elif profile and profile.role == 'Receptionist':
        department = request.POST.get('department', '')
    else:
        return HttpResponseForbidden('Only queue staff can call patients.')

    if not department or not _valid_department(department):
        return HttpResponseForbidden('No valid department is assigned to this account.')

    succeeded, message = _perform_call_next(department)
    (messages.success if succeeded else messages.warning)(request, message)
    if profile and profile.role == 'Doctor':
        return redirect('doctor_dashboard')
    if profile and profile.role == 'Receptionist':
        return redirect(f'{reverse("receptionist_dashboard")}?department={department}')
    return redirect(_queue_url(department))


def _can_manage_token(user, token, action):
    profile = _profile_for(user)
    if _is_admin(user):
        return True
    if profile is None:
        return False
    if profile.role == 'Receptionist':
        return True
    return (
        profile.role == 'Doctor'
        and action in ('Completed', 'Skipped')
        and profile.department == token.department
    )


def _transition_token(request, token_id, new_status):
    token = get_object_or_404(PatientToken, pk=token_id)
    if not _can_manage_token(request.user, token, new_status):
        return HttpResponseForbidden('You cannot manage this patient token.')

    try:
        with transaction.atomic():
            token = PatientToken.objects.select_for_update().get(pk=token_id)
            expected_status = 'Waiting' if new_status == 'Cancelled' else 'Serving'
            if token.status != expected_status:
                messages.warning(
                    request,
                    f'Only {expected_status.lower()} tokens can be {new_status.lower()}.',
                )
            else:
                token.status = new_status
                token.save(update_fields=['status'])
                _notify_status_change(token)
                messages.success(
                    request,
                    f'Token #{token.token_number} marked {new_status.lower()}.',
                )
    except (IntegrityError, OperationalError):
        messages.error(request, 'The queue changed while processing. Please refresh and try again.')
    return redirect(_dashboard_for_user(request.user, token.department))


def _dashboard_for_user(user, department):
    profile = _profile_for(user)
    if profile and profile.role == 'Doctor':
        return reverse('doctor_dashboard')
    if profile and profile.role == 'Receptionist':
        return f'{reverse("receptionist_dashboard")}?department={department}'
    return _queue_url(department)


@login_required
@require_POST
def complete_patient(request, patient_id):
    return _transition_token(request, patient_id, 'Completed')


@login_required
@require_POST
def skip_patient(request, patient_id):
    return _transition_token(request, patient_id, 'Skipped')


@login_required
@require_POST
def cancel_patient(request, patient_id):
    return _transition_token(request, patient_id, 'Cancelled')


@_role_required('Doctor')
@require_POST
def toggle_doctor_availability(request):
    profile = request.user.profile
    profile.is_available = not profile.is_available
    profile.save(update_fields=['is_available'])
    availability = 'available' if profile.is_available else 'unavailable'
    messages.success(request, f'Your status is now {availability}.')
    return redirect('doctor_dashboard')


@_role_required('Doctor')
def doctor_dashboard(request):
    profile = request.user.profile
    if not profile.department:
        messages.error(request, 'Ask an administrator to assign your department.')
        return redirect('home')

    today = timezone.localdate()
    department_tokens = PatientToken.objects.filter(
        department=profile.department,
        created_at__date=today,
    )
    tokens = PatientToken.objects.filter(
        department=profile.department,
        status__in=['Waiting', 'Serving'],
    ).order_by('created_at', 'pk')
    return render(request, 'doctor_dashboard.html', {
        'profile': profile,
        'department': profile.department,
        'is_available': profile.is_available,
        'today': today,
        'total_today': department_tokens.count(),
        'waiting_count': department_tokens.filter(status='Waiting').count(),
        'serving_count': department_tokens.filter(status='Serving').count(),
        'completed_count': department_tokens.filter(status='Completed').count(),
        'queue': tokens,
        'history': department_tokens.filter(
            status__in=['Completed', 'Skipped', 'Cancelled']
        ).order_by('-created_at', '-pk')[:30],
        'notifications': PatientNotification.objects.filter(
            user=request.user
        )[:20],
        'unread_count': PatientNotification.objects.filter(
            user=request.user,
            is_read=False,
        ).count(),
    })


def _search_tokens(search_query, department=None):
    tokens = PatientToken.objects.all()
    if department:
        tokens = tokens.filter(department=department)
    if search_query:
        match = Q(patient_name__icontains=search_query) | Q(mobile__icontains=search_query)
        if search_query.isdigit():
            match |= Q(token_number=int(search_query))
        tokens = tokens.filter(match)
    return tokens


def _today_counts(tokens):
    today_tokens = tokens.filter(created_at__date=timezone.localdate())
    return {
        'total_today': today_tokens.count(),
        'waiting_count': today_tokens.filter(status='Waiting').count(),
        'serving_count': today_tokens.filter(status='Serving').count(),
        'completed_count': today_tokens.filter(status='Completed').count(),
    }


def _render_receptionist_dashboard(request, registration_form=None,
                                   booking_form=None):
    departments = PatientToken.DEPARTMENT_CHOICES
    selected_department = request.GET.get('department', '')
    if selected_department and not _valid_department(selected_department):
        selected_department = ''
    search_query = request.GET.get('search', '').strip()
    tokens = _search_tokens(search_query, selected_department or None)
    context = {
        'departments': departments,
        'selected_department': selected_department,
        'search_query': search_query,
        'tokens': tokens.order_by('-created_at', '-pk')[:100],
        'registration_form': registration_form or PatientRegistrationForm(prefix='register'),
        'booking_form': booking_form or ReceptionistBookingForm(prefix='book'),
        'notifications': PatientNotification.objects.filter(
            user=request.user
        )[:20],
        'unread_count': PatientNotification.objects.filter(
            user=request.user,
            is_read=False,
        ).count(),
    }
    context.update(_today_counts(PatientToken.objects.all()))
    return render(request, 'receptionist_dashboard.html', context)


@_role_required('Receptionist')
def receptionist_dashboard(request):
    return _render_receptionist_dashboard(request)


@_role_required('Receptionist')
def receptionist_register_patient(request):
    if request.method != 'POST':
        return redirect('receptionist_dashboard')
    form = PatientRegistrationForm(request.POST, prefix='register')
    if form.is_valid():
        with transaction.atomic():
            user = form.save()
            PatientProfile.objects.create(
                user=user,
                mobile=form.cleaned_data['mobile'],
                role='Patient',
            )
            _notify_role(
                'Receptionist',
                'NewPatient',
                f'New patient account registered: {user.get_full_name() or user.username}.',
                f'patient-registered:{user.pk}',
            )
        messages.success(request, 'Patient registered successfully.')
    else:
        messages.error(request, 'Please correct the patient registration form.')
        return _render_receptionist_dashboard(
            request,
            registration_form=form,
        )
    return redirect('receptionist_dashboard')


@_role_required('Receptionist')
def receptionist_book_token(request):
    if request.method != 'POST':
        return redirect('receptionist_dashboard')
    form = ReceptionistBookingForm(request.POST, prefix='book')
    if form.is_valid():
        try:
            with transaction.atomic():
                token = form.save(commit=False)
                token.save()
                _notify_booking(token)
        except (IntegrityError, OperationalError):
            messages.error(request, 'The token could not be booked because the queue changed. Please try again.')
        else:
            if token.user_id is None:
                query = urlencode({
                    'access_key': _token_tracking_access_key(token),
                })
                return redirect(
                    f'{reverse("receptionist_booking_success")}?{query}'
                )
            messages.success(
                request,
                f'Token #{token.token_number} linked to patient account '
                f'@{token.user.username}. It will appear in that account\'s '
                'Patient Dashboard.',
            )
    else:
        messages.error(request, 'Please correct the token booking form.')
        return _render_receptionist_dashboard(
            request,
            booking_form=form,
        )
    department = request.POST.get('book-department', '')
    if _valid_department(department):
        return redirect(f'{reverse("receptionist_dashboard")}?department={department}')
    return redirect('receptionist_dashboard')


@_role_required('Receptionist')
def receptionist_booking_success(request):
    token = _walk_in_token_from_access_key(
        request.GET.get('access_key', '')
    )
    return render(request, 'success.html', {
        'patient': token,
        'tracking_url': _token_tracking_url(token),
        'dashboard_url': reverse('receptionist_dashboard'),
    })


def _queue_dashboard_context(department, search_query):
    all_patients = PatientToken.objects.filter(department=department)
    total_patients = all_patients.count()
    waiting_count = all_patients.filter(status='Waiting').count()
    serving_count = all_patients.filter(status='Serving').count()
    completed_count = all_patients.filter(status='Completed').count()
    skipped_count = all_patients.filter(status='Skipped').count()
    cancelled_count = all_patients.filter(status='Cancelled').count()
    if search_query:
        match = Q(patient_name__icontains=search_query) | Q(mobile__icontains=search_query)
        if search_query.isdigit():
            match |= Q(token_number=int(search_query))
        all_patients = all_patients.filter(match)
    return {
        'departments': PatientToken.DEPARTMENT_CHOICES,
        'selected_department': department,
        'waiting_patients': all_patients.filter(status='Waiting').order_by('created_at', 'pk'),
        'serving_patients': all_patients.filter(status='Serving').order_by('created_at', 'pk'),
        'completed_patients': all_patients.filter(status='Completed').order_by('-created_at', '-pk'),
        'skipped_patients': all_patients.filter(status='Skipped').order_by('-created_at', '-pk'),
        'cancelled_patients': all_patients.filter(status='Cancelled').order_by('-created_at', '-pk'),
        'total_patients': total_patients,
        'waiting_count': waiting_count,
        'serving_count': serving_count,
        'completed_count': completed_count,
        'skipped_count': skipped_count,
        'cancelled_count': cancelled_count,
        'search_query': search_query,
    }


@login_required
def queue_dashboard(request):
    if not _is_admin(request.user):
        return HttpResponseForbidden('Only administrators can access this dashboard.')
    departments = PatientToken.DEPARTMENT_CHOICES
    department = request.GET.get('department', 'General Medicine')
    if not _valid_department(department):
        department = departments[0][0]
    if request.method == 'POST':
        succeeded, message = _perform_call_next(department)
        (messages.success if succeeded else messages.warning)(request, message)
        return redirect(_queue_url(department))
    context = _queue_dashboard_context(
        department,
        request.GET.get('search', '').strip(),
    )
    return render(request, 'queue_dashboard.html', context)


@login_required
def admin_analytics(request):
    if not _is_admin(request.user):
        return HttpResponseForbidden('Only administrators can access analytics.')
    report_date = timezone.localdate()
    date_value = request.GET.get('date', '')
    if date_value:
        parsed_date = parse_date(date_value)
        if parsed_date is None:
            return HttpResponse('Enter a valid date in YYYY-MM-DD format.', status=400)
        report_date = parsed_date

    daily_tokens = PatientToken.objects.filter(created_at__date=report_date)
    department_stats = []
    for value, label in PatientToken.DEPARTMENT_CHOICES:
        department_tokens = daily_tokens.filter(department=value)
        department_stats.append({
            'department': label,
            'total': department_tokens.count(),
            'waiting': department_tokens.filter(status='Waiting').count(),
            'serving': department_tokens.filter(status='Serving').count(),
            'completed': department_tokens.filter(status='Completed').count(),
            'skipped': department_tokens.filter(status='Skipped').count(),
            'cancelled': department_tokens.filter(status='Cancelled').count(),
            'available_doctors': PatientProfile.objects.filter(
                role='Doctor',
                department=value,
                is_available=True,
            ).count(),
            'total_doctors': PatientProfile.objects.filter(
                role='Doctor',
                department=value,
            ).count(),
        })
    return render(request, 'admin_analytics.html', {
        'report_date': report_date,
        'department_stats': department_stats,
        'total_today': daily_tokens.count(),
        'waiting_count': daily_tokens.filter(status='Waiting').count(),
        'serving_count': daily_tokens.filter(status='Serving').count(),
        'completed_count': daily_tokens.filter(status='Completed').count(),
        'report_url': f'{reverse("daily_report_download")}?date={report_date.isoformat()}',
    })


def _csv_safe(value):
    value = str(value or '')
    if value.startswith(('=', '+', '-', '@', '\t', '\r', '\n')):
        return "'" + value
    return value


@login_required
def daily_report_download(request):
    profile = _profile_for(request.user)
    if not (_is_admin(request.user) or (
        profile and profile.role in ('Doctor', 'Receptionist')
    )):
        return HttpResponseForbidden('Only hospital staff can download reports.')

    date_value = request.GET.get('date', '')
    report_date = parse_date(date_value) if date_value else timezone.localdate()
    if report_date is None:
        return HttpResponse('Enter a valid date in YYYY-MM-DD format.', status=400)

    requested_department = request.GET.get('department', '')
    if profile and profile.role == 'Doctor':
        if not profile.department:
            return HttpResponseForbidden('No department is assigned to this doctor.')
        department = profile.department
    elif requested_department:
        if not _valid_department(requested_department):
            return HttpResponse('Select a valid department.', status=400)
        department = requested_department
    else:
        department = ''

    tokens = PatientToken.objects.filter(created_at__date=report_date)
    if department:
        tokens = tokens.filter(department=department)
    tokens = tokens.order_by('department', 'created_at', 'pk')

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = (
        f'attachment; filename="queuecare-report-{report_date.isoformat()}.csv"'
    )
    writer = csv.writer(response)
    writer.writerow([
        'Date', 'Booking time', 'Department', 'Token number',
        'Patient name', 'Mobile', 'Status',
    ])
    for token in tokens.iterator():
        writer.writerow([
            report_date.isoformat(),
            timezone.localtime(token.created_at).strftime('%H:%M:%S'),
            _csv_safe(token.department),
            token.token_number,
            _csv_safe(token.patient_name),
            _csv_safe(token.mobile),
            _csv_safe(token.status),
        ])
    return response


def track_token(request):
    patient = None
    error = None
    waiting_position = None
    patients_ahead = None
    estimated_wait = None
    predicted_wait_minutes = None
    prediction_source = None
    can_view_details = False
    departments = PatientToken.DEPARTMENT_CHOICES
    token_number = request.GET.get('token_number', '')
    department = request.GET.get('department', '')
    access_key = request.GET.get('access_key', '')

    if access_key:
        patient = _walk_in_token_from_access_key(access_key)
        department = patient.department
        token_number = str(patient.token_number)
        waiting_position, patients_ahead, estimated_wait = _queue_position(patient)
        predicted_wait_minutes, prediction_source = _saved_wait_prediction(
            patient,
            estimated_wait,
        )
    elif department and not _valid_department(department):
        error = 'Please select a valid department.'
    elif token_number:
        if token_number.isdigit() and department:
            patient = PatientToken.objects.filter(
                token_number=int(token_number),
                department=department,
            ).first()
            if patient is None:
                error = 'Token number not found in this department.'
            elif patient.user_id:
                profile = _profile_for(request.user) if request.user.is_authenticated else None
                authorized = (
                    request.user.is_authenticated
                    and (
                        patient.user_id == request.user.pk
                        or _is_admin(request.user)
                        or (
                            profile
                            and profile.role == 'Doctor'
                            and profile.department == patient.department
                        )
                        or (profile and profile.role == 'Receptionist')
                    )
                )
                if not authorized:
                    raise Http404
                can_view_details = True
            else:
                can_view_details = request.user.is_authenticated and (
                    _is_admin(request.user)
                    or (
                        _profile_for(request.user)
                        and _profile_for(request.user).role in ('Doctor', 'Receptionist')
                    )
                )
                if not can_view_details:
                    raise Http404

            if patient is not None:
                waiting_position, patients_ahead, estimated_wait = _queue_position(patient)
                predicted_wait_minutes, prediction_source = _saved_wait_prediction(
                    patient,
                    estimated_wait,
                )
        else:
            error = 'Please enter a valid token number and department.'

    return render(request, 'track_token.html', {
        'patient': patient,
        'can_view_details': can_view_details,
        'error': error,
        'waiting_position': waiting_position,
        'patients_ahead': patients_ahead,
        'estimated_wait': estimated_wait,
        'predicted_wait_minutes': predicted_wait_minutes,
        'prediction_source': prediction_source,
        'departments': departments,
        'selected_department': department,
        'searched_token': token_number,
        'access_key': access_key,
    })
