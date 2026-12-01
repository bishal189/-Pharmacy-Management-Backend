from django.urls import path
from rest_framework.routers import SimpleRouter

from .views import (
    BatchViewSet,
    ExpiringSoonView,
    LowStockView,
    StockInView,
    StockMovementViewSet,
)

router = SimpleRouter()
router.register("batches", BatchViewSet, basename="batch")
router.register("stock-movements", StockMovementViewSet, basename="stock-movement")

urlpatterns = [
    path("inventory/stock-in/", StockInView.as_view(), name="stock-in"),
    path("inventory/low-stock/", LowStockView.as_view(), name="low-stock"),
    path("inventory/expiring-soon/", ExpiringSoonView.as_view(), name="expiring-soon"),
    *router.urls,
]
