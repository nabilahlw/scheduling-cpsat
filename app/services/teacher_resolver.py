from app.core.errors import BadRequest
from app.repositories.teacher_repository import TeacherRepository


class TeacherResolver:
    """id -> guru resmi. Hanya id guru aktif yang diterima (id selalu unik, tidak ambigu)."""

    def __init__(self, teachers: TeacherRepository):
        self.teachers = teachers

    def resolve_ids(self, ids, reject_duplicates=False):
        """Return [(id, nama)] dengan urutan masukan. id tidak ada -> 400; guru sudah dihapus -> 400.
        id dobel: ditolak (reject_duplicates=True) atau digabung diam-diam."""
        by_id = {t.id: t for t in self.teachers.all()}

        resolved, seen, unknown, deleted = [], set(), [], []
        for raw in ids:
            if isinstance(raw, bool) or not isinstance(raw, int):
                raise BadRequest(f"Id guru harus berupa angka, bukan {raw!r}.")
            if raw in seen:
                if reject_duplicates:
                    raise BadRequest(f"Guru dengan id {raw} ditulis lebih dari sekali.")
                continue
            seen.add(raw)
            t = by_id.get(raw)
            if t is None:
                unknown.append(raw)
            elif t.deleted_at is not None:
                deleted.append({"id": t.id, "name": t.name})
            else:
                resolved.append((t.id, t.name))

        if deleted:
            label = ", ".join(f"{d['id']} ({d['name']})" for d in deleted)
            raise BadRequest(f"Guru sudah dihapus: {label}. Pulihkan lewat POST /api/teachers.",
                             extra={"deleted_teachers": deleted})
        if unknown:
            raise BadRequest("Id guru tidak ada di daftar guru resmi: " + ", ".join(map(str, unknown)) +
                             ". Lihat daftar id di GET /api/teachers.",
                             extra={"unknown_teacher_ids": unknown})
        return resolved
