from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models
from django.db.models import Q


class Role(models.TextChoices):
    STUDENT = "STUDENT", "Student"
    REPORTER = "REPORTER", "Reporter (faculty or campus security)"
    PREFECT = "PREFECT", "Prefect of Discipline and authorized staff"
    CLEARANCE = "CLEARANCE", "Clearance Officer / Registrar"
    ADMIN = "ADMIN", "System Administrator"


class AccountStatus(models.TextChoices):
    ACTIVE = "ACTIVE", "Active"
    INACTIVE = "INACTIVE", "Inactive"


ADMIN_SITE_APPS = frozenset({"accounts"})


class UserAccountManager(BaseUserManager):
    use_in_migrations = True

    def create_user(self, username, password=None, *, full_name, role, student=None):
        if not username:
            raise ValueError("The username must be set.")
        user = self.model(username=username, full_name=full_name, role=role, student=student)
        user.set_password(password)
        user.full_clean(exclude=["password"])
        user.save(using=self._db)
        return user

    def create_superuser(self, username, password=None, *, full_name, **extra_fields):
        return self.create_user(username, password, full_name=full_name, role=Role.ADMIN, **extra_fields)


class UserAccount(AbstractBaseUser):

    last_login = None

    user_id = models.AutoField(primary_key=True)
    student = models.OneToOneField(
        "students.Student",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="user_account",
        help_text="Set only for student accounts.",
    )
    username = models.CharField(max_length=150, unique=True)
    password = models.CharField("password hash", max_length=128, db_column="password_hash")
    full_name = models.CharField(max_length=150)
    role = models.CharField(max_length=20, choices=Role.choices)
    status = models.CharField(max_length=10, choices=AccountStatus.choices, default=AccountStatus.ACTIVE)

    objects = UserAccountManager()

    USERNAME_FIELD = "username"
    REQUIRED_FIELDS = ["full_name"]

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(role__in=Role.values), name="accounts_useraccount_role_valid"
            ),
            models.CheckConstraint(
                condition=Q(status__in=AccountStatus.values), name="accounts_useraccount_status_valid"
            ),
            models.CheckConstraint(
                condition=(
                    Q(role=Role.STUDENT, student__isnull=False)
                    | (~Q(role=Role.STUDENT) & Q(student__isnull=True))
                ),
                name="accounts_useraccount_student_link_iff_student_role",
            ),
        ]

    def __str__(self) -> str:
        return self.username

    @property
    def is_active(self) -> bool:
        return self.status == AccountStatus.ACTIVE

    @property
    def is_staff(self) -> bool:
        return self.is_active and self.role == Role.ADMIN

    def has_perm(self, perm, obj=None) -> bool:
        return self.is_staff and perm.split(".")[0] in ADMIN_SITE_APPS

    def has_module_perms(self, app_label) -> bool:
        return self.is_staff and app_label in ADMIN_SITE_APPS
