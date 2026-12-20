from __future__ import annotations

import importlib
import re
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any

MAX_VIDEO_SECONDS = 180
MAX_VIDEO_SAMPLES = 24
SUPPORTED_IMAGE_TYPES = {".jpg", ".jpeg", ".png", ".webp"}
SUPPORTED_VIDEO_TYPES = {".avi", ".mkv", ".mov", ".mp4", ".webm"}
PLATE_CHARACTERS = re.compile(r"[^A-Z0-9]")

class VisionUnavailable(RuntimeError):
    pass

class InvalidMedia(ValueError):
    pass

@lru_cache(maxsize=2)
def _load_models(vehicle_model_path: str, plate_model_path: str) -> tuple[Any, Any, Any, Any]:
    vehicle_path = Path(vehicle_model_path)
    plate_path = Path(plate_model_path)

    def _resolve(path: Path) -> str:
        # If file is missing OR 0 bytes (empty), use yolov8n.pt
        if not path.is_file() or path.stat().st_size == 0:
            return "yolov8n.pt"
        return str(path)

    vehicle_path_str = _resolve(vehicle_path)
    plate_path_str = _resolve(plate_path)

    try:
        cv2 = importlib.import_module("cv2")
        easyocr = importlib.import_module("easyocr")
        ultralytics = importlib.import_module("ultralytics")
    except ImportError as error:
        raise VisionUnavailable(
            "Video recognition dependencies are not installed. "
            "Install them with `pip install -r requirements-vision.txt`."
        ) from error
    return (
        cv2,
        ultralytics.YOLO(vehicle_path_str),
        ultralytics.YOLO(plate_path_str),
        easyocr.Reader(["en"], gpu=False),
    )

def _box_values(box: Any) -> tuple[int, float, tuple[int, int, int, int]]:
    return (
        int(box.cls[0].item()),
        float(box.conf[0].item()),
        tuple(int(value) for value in box.xyxy[0].tolist()),
    )

def _vehicle_class(label: str) -> str | None:
    normalized = label.strip().lower().replace("_", " ").replace("-", " ")
    if normalized in {"bike", "bicycle", "motorbike", "motorcycle"}:
        return "bike"
    if normalized in {"car", "van", "lcv", "light commercial vehicle"}:
        return "car"
    if normalized in {"bus", "minibus"}:
        return "bus"
    return None

def _read_frame(frame: Any, vehicle_model: Any, plate_model: Any, reader: Any) -> dict[str, Any] | None:
    vehicle_result = vehicle_model(frame, conf=0.25, verbose=False)[0]
    vehicle_candidates: list[tuple[str, float, tuple[int, int, int, int]]] = []
    for box in vehicle_result.boxes:
        class_id, confidence, coordinates = _box_values(box)
        label = vehicle_result.names.get(class_id, "")
        vehicle_type = _vehicle_class(str(label))
        if vehicle_type:
            vehicle_candidates.append((vehicle_type, confidence, coordinates))

    # If no vehicle found, try OCR on FULL frame directly
    if not vehicle_candidates:
        print("No vehicle, trying OCR on full frame")
        readings = reader.readtext(frame, detail=1, allowlist="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")
        combined = "".join([PLATE_CHARACTERS.sub("", str(r[1]).upper()) for r in readings])
        print(f"Full Frame OCR: {combined}")
        match = re.search(r"[A-Z]{2}\d{1,2}[A-Z]{1,2}\d{4}", combined)
        if match:
            return {"vehicle_type": "bike", "plate": match.group(0), "confidence": 0.5}
        return None

    vehicle_type, vehicle_confidence, vehicle_box = max(vehicle_candidates, key=lambda item: item[1])
    print(f"Vehicle Found: {vehicle_type} | Conf: {vehicle_confidence:.2f}")

    plate_result = plate_model(frame, conf=0.25, verbose=False)[0]
    plate_candidates: list[tuple[float, tuple[int, int, int, int]]] = []
    vx1, vy1, vx2, vy2 = vehicle_box
    for box in plate_result.boxes:
        _, confidence, coordinates = _box_values(box)
        px1, py1, px2, py2 = coordinates
        center_x, center_y = (px1 + px2) / 2, (py1 + py2) / 2
        if vx1 <= center_x <= vx2 and vy1 <= center_y <= vy2:
            plate_candidates.append((confidence, coordinates))

    height, width = frame.shape[:2]
    if plate_candidates:
        _, (x1, y1, x2, y2) = max(plate_candidates, key=lambda item: item[0])
        plate_crop = frame[max(0, y1):min(height, y2), max(0, x1):min(width, x2)]
    else:
        print("Plate model failed, using vehicle crop for OCR")
        plate_crop = frame[max(0, vy1):min(height, vy2), max(0, vx1):min(width, vx2)]

    if plate_crop.size == 0:
        return None

    readings = reader.readtext(
        plate_crop,
        detail=1,
        allowlist="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789",
    )
    combined = "".join([PLATE_CHARACTERS.sub("", str(r[1]).upper()) for r in readings])
    print(f"Vehicle Crop OCR: {combined}")

    # FIX: Use Regex to extract plate from combined text, don't check length
    # "KA05TS0136YAMAHA" -> "KA05TS0136"
    match = re.search(r"[A-Z]{2}\d{1,2}[A-Z]{1,2}\d{4}", combined)
    if not match:
        # If regex fails, try individual readings
        for r in readings:
            txt = PLATE_CHARACTERS.sub("", str(r[1]).upper())
            m2 = re.search(r"[A-Z]{2}\d{1,2}[A-Z]{1,2}\d{4}", txt)
            if m2:
                match = m2
                break
    if not match:
        print(f"No plate pattern in: {combined}")
        return None

    plate = match.group(0)
    text_confidence = max([float(r[2]) for r in readings]) if readings else 0.5
    print(f"FINAL PLATE: {plate}")

    return {
        "vehicle_type": vehicle_type,
        "plate": plate,
        "confidence": round(min(vehicle_confidence, text_confidence), 3),
    }

def _best_detection(frames: list[Any], vehicle_model: Any, plate_model: Any, reader: Any) -> dict[str, Any] | None:
    observations: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for frame in frames:
        result = _read_frame(frame, vehicle_model, plate_model, reader)
        if result:
            key = (result["vehicle_type"], result["plate"])
            observations.setdefault(key, []).append(result)
    if not observations:
        return None
    results = max(
        observations.values(),
        key=lambda group: (len(group), sum(item["confidence"] for item in group)),
    )
    best = max(results, key=lambda item: item["confidence"])
    return {**best, "frames_confirmed": len(results)}

def scan_image(
    image_bytes: bytes, vehicle_model_path: str, plate_model_path: str
) -> dict[str, Any] | None:
    cv2, vehicle_model, plate_model, reader = _load_models(vehicle_model_path, plate_model_path)
    image = cv2.imdecode(
        importlib.import_module("numpy").frombuffer(image_bytes, dtype="uint8"),
        cv2.IMREAD_COLOR,
    )
    if image is None:
        raise InvalidMedia("The uploaded image could not be decoded.")
    return _best_detection([image], vehicle_model, plate_model, reader)

def scan_video(
    video_bytes: bytes,
    suffix: str,
    vehicle_model_path: str,
    plate_model_path: str,
) -> dict[str, Any] | None:
    cv2, vehicle_model, plate_model, reader = _load_models(vehicle_model_path, plate_model_path)
    with tempfile.TemporaryDirectory() as temporary_directory:
        video_path = Path(temporary_directory) / f"arrival{suffix}"
        video_path.write_bytes(video_bytes)
        capture = cv2.VideoCapture(str(video_path))
        try:
            if not capture.isOpened():
                raise InvalidMedia("The uploaded video could not be opened.")
            fps = capture.get(cv2.CAP_PROP_FPS)
            frame_count = capture.get(cv2.CAP_PROP_FRAME_COUNT)
            if fps <= 0 or frame_count <= 0:
                raise InvalidMedia("The uploaded video has no readable frames.")
            duration_seconds = frame_count / fps
            if duration_seconds > MAX_VIDEO_SECONDS:
                raise InvalidMedia(
                    f"Video must be {MAX_VIDEO_SECONDS // 60} minutes or shorter."
                )
            sample_count = min(MAX_VIDEO_SAMPLES, max(1, int(duration_seconds) + 1))
            frames = []
            for sample in range(sample_count):
                position_ms = (
                    0
                    if sample_count == 1
                    else sample * duration_seconds * 1000 / (sample_count - 1)
                )
                capture.set(cv2.CAP_PROP_POS_MSEC, position_ms)
                success, frame = capture.read()
                if success:
                    frames.append(frame)
        finally:
            capture.release()
    if not frames:
        raise InvalidMedia("No readable frames were found in the uploaded video.")
    return _best_detection(frames, vehicle_model, plate_model, reader)