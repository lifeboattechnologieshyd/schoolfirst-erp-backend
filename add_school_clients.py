# One-time: create SchoolConfiguration + BACKOFFICE SchoolClient for new school domains.
# Run on prod:
#   docker exec -i schoolfirst-erp-backend python manage.py shell < ~/add_school_clients.py 2>&1 | tail -25
from django.db import transaction
from apps.school.models.school import School, SchoolClient, SchoolConfiguration

COMMIT = True
API = "https://api.erp.schoolfirst.ai/"
OASIS = "1ddee817-8451-4b7e-94f6-cd09977a9e55"
SCHOOLS = {
    "f87b4dcf-a6e2-4e3c-b16f-9868aa44f1e4": "balajyothiadmin.schoolfirst.ai",   # BALAJYOTHI HIGH SCHOOL
    "6844ec5f-cf0b-4726-bb11-3f026aad9147": "indiankidsadmin.schoolfirst.ai",   # INDIAN KIDS HIGH SCHOOL
}
APP_FIELDS = [
    "parent_android_version", "parent_android_force_update", "parent_playstore_url",
    "parent_ios_version", "parent_ios_force_update", "parent_appstore_url",
    "admin_android_version", "admin_android_force_update", "admin_playstore_url",
    "admin_ios_version", "admin_ios_force_update", "admin_appstore_url",
]
oasis = SchoolConfiguration.objects.get(school_id=OASIS)

print("MODE:", "COMMIT" if COMMIT else "DRY RUN")
for school_id, domain in SCHOOLS.items():
    school = School.objects.get(id=school_id)
    print(f"\n{school.name} -> {domain}")

    taken = SchoolClient.all_objects.filter(identifier=domain).exclude(school=school).first()
    if taken:
        print(f"   SKIP: {domain} already belongs to {taken.school.name}")
        continue

    cfg = SchoolConfiguration.all_objects.filter(school=school).first()
    client = SchoolClient.all_objects.filter(school=school, client_type="BACKOFFICE").first()
    print("   configuration:", "exists" if cfg else "will CREATE",
          "| BACKOFFICE client:", repr(client.identifier) if client else "will CREATE")

    if not COMMIT:
        continue

    with transaction.atomic():
        if cfg is None:
            cfg = SchoolConfiguration(school=school)
        cfg.backoffice_url = f"https://{domain}/"
        cfg.api_base_url = API
        for field in APP_FIELDS:
            setattr(cfg, field, getattr(oasis, field))
        cfg.is_deleted = False
        cfg.save()

        if client is None:
            client = SchoolClient(school=school, client_type="BACKOFFICE")
        client.identifier = domain
        client.is_active = True
        client.is_deleted = False
        client.save()
    print("   DONE")

if COMMIT:
    print("\n== lookup check (same as client-info API) ==")
    for domain in SCHOOLS.values():
        c = SchoolClient.objects.filter(identifier=domain, is_active=True).select_related("school").first()
        has_cfg = bool(c and SchoolConfiguration.objects.filter(school=c.school).exists())
        print(f"   {domain} -> {c.school.name if c else 'NOT FOUND'} | config: {has_cfg}")
