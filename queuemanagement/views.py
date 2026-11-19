
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.views.decorators.http import require_POST
from .forms import PatientTokenForm
from .models import PatientToken
from django.db.models import Q


def home(request):

    departments = PatientToken.DEPARTMENT_CHOICES
    department_stats = []

    total_waiting = 0
    total_serving = 0

    for department_value, department_label in departments:

        serving_patient = PatientToken.objects.filter(
            department=department_value,
            status='Serving'
        ).order_by('token_number').first()

        waiting_count = PatientToken.objects.filter(
            department=department_value,
            status='Waiting'
        ).count()

        serving_count = PatientToken.objects.filter(
            department=department_value,
            status='Serving'
        ).count()

        department_stats.append({
            'name': department_label,
            'serving_patient': serving_patient,
            'waiting_count': waiting_count,
            'serving_count': serving_count,
            'estimated_wait': waiting_count * 20
        })

        total_waiting += waiting_count
        total_serving += serving_count

    return render(request, 'home.html', {
        'department_stats': department_stats,
        'total_waiting': total_waiting,
        'total_serving': total_serving
    })


def book_token(request):

    if request.method == 'POST':
        form = PatientTokenForm(request.POST)

        if form.is_valid():
            patient = form.save(commit=False)
            patient.token_number = None
            patient.save()

            return render(request, 'success.html', {
                'patient': patient
            })

    else:
        form = PatientTokenForm()

    return render(request, 'book_token.html', {'form': form})



@staff_member_required
def queue_dashboard(request):

    departments = PatientToken.DEPARTMENT_CHOICES

    selected_department = request.GET.get(
        'department',
        'General Medicine'
    )

    valid_departments = [d[0] for d in departments]

    if selected_department not in valid_departments:
        selected_department = 'General Medicine'

    search_query = request.GET.get('search', '').strip()

    all_patients = PatientToken.objects.filter(
        department=selected_department
    )

    # Dashboard Statistics

    total_patients = all_patients.count()

    waiting_count = all_patients.filter(
        status='Waiting'
    ).count()

    serving_count = all_patients.filter(
        status='Serving'
    ).count()

    completed_count = all_patients.filter(
        status='Completed'
    ).count()

    skipped_count = all_patients.filter(
        status='Skipped'
    ).count()

    # Search Filter

    if search_query:

        search_filter = (
            Q(patient_name__icontains=search_query) |
            Q(mobile__icontains=search_query)
        )

        if search_query.isdigit():
            search_filter |= Q(
                token_number=int(search_query)
            )

        all_patients = all_patients.filter(search_filter)

    # Patient Lists

    waiting_patients = all_patients.filter(
        status='Waiting'
    ).order_by('token_number')

    serving_patients = all_patients.filter(
        status='Serving'
    ).order_by('token_number')

    completed_patients = all_patients.filter(
        status='Completed'
    ).order_by('-created_at')

    skipped_patients = all_patients.filter(
        status='Skipped'
    ).order_by('-created_at')

    # Call Next Patient

    if request.method == 'POST':

        if PatientToken.objects.filter(
            department=selected_department,
            status='Serving'
        ).exists():

            messages.warning(
                request,
                'Please complete the current patient before calling the next patient.'
            )

        else:

            next_patient = PatientToken.objects.filter(
                department=selected_department,
                status='Waiting'
            ).order_by('token_number').first()

            if next_patient:
                next_patient.status = 'Serving'
                next_patient.save()

        return redirect(
            f'/queue-dashboard/?department={selected_department}'
        )

    return render(request, 'queue_dashboard.html', {

        'departments': departments,
        'selected_department': selected_department,

        'waiting_patients': waiting_patients,
        'serving_patients': serving_patients,
        'completed_patients': completed_patients,
        'skipped_patients': skipped_patients,

        'total_patients': total_patients,
        'waiting_count': waiting_count,
        'serving_count': serving_count,
        'completed_count': completed_count,
        'skipped_count': skipped_count,

        'search_query': search_query

    })

@staff_member_required
@require_POST
def complete_patient(request, patient_id):

    patient = get_object_or_404(
        PatientToken,
        id=patient_id
    )

    patient.status = 'Completed'
    patient.save()

    return redirect(
        f'/queue-dashboard/?department={patient.department}'
    )


def track_token(request):

    patient = None
    error = None
    waiting_position = None
    patients_ahead = None
    estimated_wait = None

    departments = PatientToken.DEPARTMENT_CHOICES

    token_number = request.GET.get('token_number', '')
    department = request.GET.get('department', '')

    valid_departments = [d[0] for d in departments]

    if department and department not in valid_departments:
        error = "Please select a valid department."

    elif token_number:

        if token_number.isdigit() and department:

            patient = PatientToken.objects.filter(
                token_number=int(token_number),
                department=department
            ).first()

            if patient is None:
                error = "Token number not found in this department."

            elif patient.status == 'Waiting':

                patients_ahead = PatientToken.objects.filter(
                    department=patient.department,
                    status='Waiting',
                    token_number__lt=patient.token_number
                ).count()

                waiting_position = patients_ahead + 1
                estimated_wait = patients_ahead * 20

            elif patient.status == 'Serving':

                waiting_position = 0
                patients_ahead = 0
                estimated_wait = 0

        else:
            error = "Please enter a valid token number and department."

    return render(request, 'track_token.html', {
        'patient': patient,
        'error': error,
        'waiting_position': waiting_position,
        'patients_ahead': patients_ahead,
        'estimated_wait': estimated_wait,
        'departments': departments,
        'selected_department': department,
        'searched_token': token_number
    })

@staff_member_required
@require_POST
def skip_patient(request, patient_id):

    patient = get_object_or_404(
        PatientToken,
        id=patient_id
    )

    patient.status = 'Skipped'
    patient.save()

    return redirect(
        f'/queue-dashboard/?department={patient.department}'
    )
