
from django.contrib import admin
from django.urls import path
from queuemanagement import views

urlpatterns = [
    path('admin/', admin.site.urls),

    path('', views.home, name='home'),

    path('register/', views.register_patient, name='register_patient'),

    path('login/', views.patient_login, name='patient_login'),

    path('logout/', views.patient_logout, name='patient_logout'),

    path('dashboard/', views.role_dashboard, name='role_dashboard'),

    path('patient-dashboard/', views.patient_dashboard, name='patient_dashboard'),

    path('doctor-dashboard/', views.doctor_dashboard, name='doctor_dashboard'),

    path(
        'doctor-dashboard/availability/',
        views.toggle_doctor_availability,
        name='toggle_doctor_availability'
    ),

    path('admin-analytics/', views.admin_analytics, name='admin_analytics'),

    path('reports/daily.csv', views.daily_report_download, name='daily_report_download'),

    path('receptionist-dashboard/', views.receptionist_dashboard, name='receptionist_dashboard'),

    path(
        'receptionist/register-patient/',
        views.receptionist_register_patient,
        name='receptionist_register_patient'
    ),

    path(
        'receptionist/book-token/',
        views.receptionist_book_token,
        name='receptionist_book_token'
    ),

    path(
        'receptionist/book-token/success/',
        views.receptionist_booking_success,
        name='receptionist_booking_success'
    ),

    path('book-token/', views.book_token, name='book_token'),

    path('queue-dashboard/', views.queue_dashboard, name='queue_dashboard'),

    path('edit-profile/', views.edit_profile, name='edit_profile'),

    path('live-queue-updates/', views.live_queue_updates, name='live_queue_updates'),

    path('notifications/updates/', views.notification_updates, name='notification_updates'),

    path('staff/live-updates/', views.staff_live_updates, name='staff_live_updates'),

    path(
        'notifications/<int:notification_id>/read/',
        views.mark_notification_read,
        name='mark_notification_read'
    ),

    path(
        'notifications/read-all/',
        views.mark_all_notifications_read,
        name='mark_all_notifications_read'
    ),

    path('call-next/', views.call_next_patient, name='call_next_patient'),

    path(
        'complete-patient/<int:patient_id>/',
        views.complete_patient,
        name='complete_patient'
    ),

    path(
        'skip-patient/<int:patient_id>/',
        views.skip_patient,
        name='skip_patient'
    ),

    path(
        'cancel-patient/<int:patient_id>/',
        views.cancel_patient,
        name='cancel_patient'
    ),

    path('track-token/', views.track_token, name='track_token'),
]

handler404 = 'queuemanagement.views.custom_not_found'
handler500 = 'queuemanagement.views.custom_server_error'
