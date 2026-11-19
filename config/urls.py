
from django.contrib import admin
from django.urls import path
from queuemanagement import views

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', views.home, name='home'),
    path('book-token/', views.book_token, name='book_token'),
    path('queue-dashboard/', views.queue_dashboard, name='queue_dashboard'),
    path('complete-patient/<int:patient_id>/', views.complete_patient, name='complete_patient'),
    path('skip-patient/<int:patient_id>/', views.skip_patient, name='skip_patient'),
    path('track-token/', views.track_token, name='track_token'),
]
