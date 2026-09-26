from rest_framework import serializers
from vehicles.models import (
    Vehicle,
    Brand,
    Driver,
    Enterprise,
    VehicleDriver,
    Manager,
    VehicleTrackPoint,
    VehicleTrip,
    VehicleReport,
    ResultPair,
    DailyReport,
    WeeklyReport,
    MonthlyReport,
    RandomReport
)
from rest_framework_gis.serializers import GeoFeatureModelSerializer
from vehicles.services.geocoding import reverse_geocode

from django.utils import timezone
from zoneinfo import ZoneInfo
import json


class BrandsSerializer(serializers.ModelSerializer):
    class Meta:
        model = Brand
        fields = [
            "product_name",
            "car_class",
            "fuel_tank_capacity",
            "maximum_load_kg",
            "country_of_origin",
            "number_of_passengers",
        ]


class VehiclesSerializer(serializers.ModelSerializer):
    car_purchase_time = serializers.SerializerMethodField()

    class Meta:
        model = Vehicle
        fields = [
            "id",
            "plate_number",
            "prod_date",
            "odometer",
            "price",
            "color",
            "brand",
            "car_purchase_time",
        ]

    def validate_odometer(self, value):
        if value < 0:
            raise serializers.ValidationError(
                "Odometer cannot be negative."
            )
        return value

    def validate_price(self, value):
        if value < 0:
            raise serializers.ValidationError(
                "Price cannot be negative."
            )
        return value

    def get_car_purchase_time(self, obj):
        if not obj.car_purchase_time:
            return None

        utc_time = obj.car_purchase_time_utc
        if timezone.is_naive(utc_time):
            utc_time = timezone.make_aware(utc_time, timezone.utc)

        tz_name = obj.enterprise.timezone or "UTC"
        local_time = utc_time.astimezone(ZoneInfo(tz_name))
        return local_time.isoformat()


class DriversSerializer(serializers.ModelSerializer):
    vehicles = serializers.SerializerMethodField()
    active_vehicle = serializers.SerializerMethodField()

    class Meta:
        model = Driver
        fields = ["id", "full_name", "salary", "vehicles", "active_vehicle"]

    def get_vehicles(self, obj) -> list[dict]:
        vehicles_qs = Vehicle.objects.filter(vehicle_drivers__driver=obj)
        if vehicles_qs.exists():
            return list(vehicles_qs.values_list("id", flat=True))
        return []

    def get_active_vehicle(self, obj):
        active_vds = (
            obj.vehicle_drivers.filter(is_active=True)
            .values_list("vehicle__id", flat=True)
            .first()
        )
        if active_vds:
            return active_vds
        return -1


class EnterprisesSerializer(serializers.ModelSerializer):
    drivers = serializers.PrimaryKeyRelatedField(many=True, read_only=True)
    vehicles = serializers.PrimaryKeyRelatedField(many=True, read_only=True)

    class Meta:
        model = Enterprise
        fields = ["name", "city", "vehicles", "drivers"]


class ManagersSerializer(serializers.ModelSerializer):
    vehicles = serializers.SerializerMethodField()
    drivers = serializers.SerializerMethodField()

    class Meta:
        model = Manager
        fields = ["full_name", "enterprises", "vehicles", "drivers"]

    def get_drivers(self, obj):
        enterprise_ids = obj.enterprises.values_list("id", flat=True)

        return list(
            Driver.objects.filter(
                enterprise_id__in=enterprise_ids
            ).values_list("id", flat=True)
        )

    def get_vehicles(self, obj):
        vehicles = (
            Vehicle.objects.filter(
                enterprise__in=obj.enterprises.all()
            )
            .select_related("enterprise", "brand")
        )

        vehicles_list = []

        for v in vehicles:
            car_purchase_time = None
            if v.car_purchase_time:
                utc_time = v.car_purchase_time
                if timezone.is_naive(utc_time):
                    utc_time = timezone.make_aware(utc_time, timezone.utc)

                tz_name = v.enterprise.timezone or "UTC"
                local_time = utc_time.astimezone(ZoneInfo(tz_name))
                car_purchase_time = local_time.isoformat()

            vehicles_list.append(
                {
                    "id": v.id,
                    "plate_number": v.plate_number,
                    "brand": v.brand.id if v.brand else None,
                    "car_purchase_time": car_purchase_time,
                    "enterprise": v.enterprise.id if v.enterprise else None,
                }
            )

        return vehicles_list


class VehicleTrackPointSerializer(serializers.ModelSerializer):
    timestamp = serializers.SerializerMethodField()

    class Meta:
        model = VehicleTrackPoint
        fields = ["point", "timestamp"] #deleted trip field

    def get_timestamp(self, obj):
        utc_time = obj.timestamp
        tz_name = (
            obj.vehicle.enterprise.timezone
            if hasattr(obj.vehicle, "enterprise")
            else "UTC"
        )
        local_time = utc_time.astimezone(ZoneInfo(tz_name))
        return local_time.isoformat()


class VehicleTrackPointGeoSerializer(serializers.Serializer):

    def to_representation(self, instance):
        tz_name = "UTC"
        if (
            hasattr(instance.vehicle, "enterprise")
            and instance.vehicle.enterprise.timezone
        ):
            tz_name = instance.vehicle.enterprise.timezone

        timestamp_formatted = instance.timestamp.astimezone(
            ZoneInfo(tz_name)
        ).isoformat()
        trip = getattr(instance, "trip", None)
        if trip is None:
            trip = VehicleTrip.objects.filter(
                vehicle=instance.vehicle,
                start_timestamp__lte=instance.timestamp,
                end_timestamp__gte=instance.timestamp,
            ).first()

        trip_id = trip.id if trip else None

        feature_data = {
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [float(instance.point.x), float(instance.point.y)],
            },
            "properties": {
                "timestamp": timestamp_formatted,
                "trip_id": trip_id,
            },
        }

        return json.loads(json.dumps(feature_data, ensure_ascii=False))


class VehicleTripSerializer(serializers.ModelSerializer):
    start_point_id = serializers.IntegerField(read_only=True)
    end_point_id = serializers.IntegerField(read_only=True)
    start_address = serializers.SerializerMethodField()
    end_address = serializers.SerializerMethodField()

    class Meta:
        model = VehicleTrip
        fields = [
            "id",
            "start_timestamp",
            "end_timestamp",
            "start_point_id",
            "end_point_id",
            "start_address",
            "end_address",
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)

        tz_name = "UTC"
        if (
            hasattr(instance.vehicle, "enterprise")
            and instance.vehicle.enterprise.timezone
        ):
            tz_name = instance.vehicle.enterprise.timezone

        tz = ZoneInfo(tz_name)

        start_ts = instance.start_timestamp

        data["start_timestamp"] = start_ts.astimezone(tz).isoformat()

        end_ts = instance.end_timestamp

        data["end_timestamp"] = end_ts.astimezone(tz).isoformat()

        return data

    def get_start_address(self, obj):
        if not obj.start_point_id:
            return None

        try:
            point = VehicleTrackPoint.objects.get(id=obj.start_point_id)
            return reverse_geocode(point.point.y, point.point.x)
        except VehicleTrackPoint.DoesNotExist:
            return None

    def get_end_address(self, obj):
        if not obj.end_point_id:
            return None

        try:
            point = VehicleTrackPoint.objects.get(id=obj.end_point_id)
            return reverse_geocode(point.point.y, point.point.x)
        except VehicleTrackPoint.DoesNotExist:
            return None


class ResultPairSerializer(serializers.ModelSerializer):
    class Meta:
        model = ResultPair
        fields = ['id', 'duration', 'value']


class VehicleReportSerializer(serializers.ModelSerializer):
    results = ResultPairSerializer(many=True, read_only=True)  # related_name='results'

    class Meta:
        model = VehicleReport
        fields = [
            'id', 'vehicle', 'report_name', 'report_start_date',
            'report_end_date', 'report_period', 'report_result', 'results'
        ]


class DailyReportSerializer(VehicleReportSerializer):
    class Meta(VehicleReportSerializer.Meta):
        model = DailyReport


class WeeklyReportSerializer(VehicleReportSerializer):
    class Meta(VehicleReportSerializer.Meta):
        model = WeeklyReport


class MonthlyReportSerializer(VehicleReportSerializer):
    class Meta(VehicleReportSerializer.Meta):
        model = MonthlyReport


class RandomReportSerializer(VehicleReportSerializer):
    class Meta(VehicleReportSerializer.Meta):
        model = RandomReport
