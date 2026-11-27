from typing import List

from pydantic import BaseModel, Field


class NameBody(BaseModel):
    name: str
    confirm_new: bool = False  # lewati peringatan "nama mirip guru lain"


class AvailabilityItem(BaseModel):
    teacher_id: int = Field(..., gt=0)  # id dari GET /api/teachers
    day: str
    ranges: List[List[str]]  # [["07:00","10:00"],["13:00","16:00"]]
