"""Every address is in talkingscoresapp/urls.py."""
from django.urls import include, path

urlpatterns = [
    path('', include('talkingscoresapp.urls')),
]
