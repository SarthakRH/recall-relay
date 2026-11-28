from django.urls import path

from recalls import views

urlpatterns = [
    path("feed-status", views.FeedStatusView.as_view(), name="feed-status"),
]
