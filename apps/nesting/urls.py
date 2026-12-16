from django.urls import path

from . import views

urlpatterns = [
    path('designs/', views.Designs.as_view()),
    path('parts/', views.Parts.as_view()),
    path('parts/<int:pk>/', views.PartDetail.as_view()),
    path('parts/<int:pk>/start/', views.PartStart.as_view()),
    path('parts/<int:pk>/images/', views.PartImages.as_view()),
    path('part-images/<int:pk>/', views.PartImageDetail.as_view()),
    path('works/', views.Works.as_view()),
    path('works/<int:pk>/', views.WorkDetail.as_view()),
    path('works/<int:pk>/<str:action>/', views.WorkAction.as_view()),
    path('uses/<int:pk>/return/', views.UseReturn.as_view()),
    path('sheets/', views.Sheets.as_view()),
    path('sheets/<int:pk>/', views.SheetDetail.as_view()),
    path('sheets/<int:pk>/stock/', views.SheetStock.as_view()),
]
