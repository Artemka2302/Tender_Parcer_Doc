from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4


class ImagePreprocessUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class EnhancedImage:
    path: Path
    metadata: dict[str, Any]
    warnings: list[str] = field(default_factory=list)


def enhance_image(
    source: Path,
    work_dir: Path,
    *,
    min_short_side: int,
    max_long_side: int,
    max_upscale: float,
) -> EnhancedImage:
    try:
        import cv2
        import numpy as np
        from PIL import Image, ImageOps
    except ImportError as error:
        raise ImagePreprocessUnavailable(
            "image preprocessing requires opencv-python-headless and Pillow"
        ) from error

    with Image.open(source) as opened:
        image = ImageOps.exif_transpose(opened).convert("RGB")
        pixels = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)

    original_height, original_width = pixels.shape[:2]
    original_gray = cv2.cvtColor(pixels, cv2.COLOR_BGR2GRAY)
    blur_before = _blur_score(original_gray, cv2)
    contrast_before = float(original_gray.std())

    pixels, perspective_corrected = _correct_perspective(pixels, cv2, np)
    height, width = pixels.shape[:2]
    short_side = min(height, width)
    long_side = max(height, width)
    scale = max(1.0, min_short_side / max(short_side, 1))
    scale = min(scale, max_upscale, max_long_side / max(long_side, 1))
    if scale > 1.01:
        pixels = cv2.resize(
            pixels,
            None,
            fx=scale,
            fy=scale,
            interpolation=cv2.INTER_CUBIC,
        )

    gray = cv2.cvtColor(pixels, cv2.COLOR_BGR2GRAY)
    gray, deskew_angle = _deskew(gray, cv2, np)
    clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8))
    enhanced = clahe.apply(gray)
    enhanced = cv2.bilateralFilter(enhanced, 5, 35, 35)
    softened = cv2.GaussianBlur(enhanced, (0, 0), 1.1)
    enhanced = cv2.addWeighted(enhanced, 1.45, softened, -0.45, 0)

    target = work_dir / f"enhanced-{uuid4().hex}.png"
    target.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(target), enhanced):
        raise RuntimeError(f"could not write enhanced image: {target}")

    result_height, result_width = enhanced.shape[:2]
    metadata = {
        "preprocessed": True,
        "original_width": original_width,
        "original_height": original_height,
        "width": result_width,
        "height": result_height,
        "upscale_factor": round(float(scale), 3),
        "perspective_corrected": perspective_corrected,
        "deskew_angle": round(float(deskew_angle), 3),
        "blur_score_before": round(blur_before, 2),
        "blur_score_after": round(_blur_score(enhanced, cv2), 2),
        "contrast_before": round(contrast_before, 2),
        "contrast_after": round(float(enhanced.std()), 2),
    }
    warnings = []
    if blur_before < 45:
        warnings.append("source_image_is_blurry")
    if contrast_before < 25:
        warnings.append("source_image_has_low_contrast")
    return EnhancedImage(path=target, metadata=metadata, warnings=warnings)


def _blur_score(gray: Any, cv2: Any) -> float:
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def _correct_perspective(image: Any, cv2: Any, np: Any) -> tuple[Any, bool]:
    height, width = image.shape[:2]
    if min(height, width) < 400:
        return image, False
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blurred, 60, 180)
    edges = cv2.dilate(edges, np.ones((3, 3), dtype=np.uint8), iterations=1)
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    page_area = float(height * width)
    for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:8]:
        area = float(cv2.contourArea(contour))
        if not 0.35 * page_area <= area <= 0.98 * page_area:
            continue
        perimeter = cv2.arcLength(contour, True)
        polygon = cv2.approxPolyDP(contour, 0.02 * perimeter, True)
        if len(polygon) != 4:
            continue
        points = _order_points(polygon.reshape(4, 2).astype("float32"), np)
        top_left, top_right, bottom_right, bottom_left = points
        target_width = int(
            max(
                np.linalg.norm(bottom_right - bottom_left),
                np.linalg.norm(top_right - top_left),
            )
        )
        target_height = int(
            max(
                np.linalg.norm(top_right - bottom_right),
                np.linalg.norm(top_left - bottom_left),
            )
        )
        if target_width < 300 or target_height < 300:
            continue
        destination = np.array(
            [
                [0, 0],
                [target_width - 1, 0],
                [target_width - 1, target_height - 1],
                [0, target_height - 1],
            ],
            dtype="float32",
        )
        transform = cv2.getPerspectiveTransform(points, destination)
        corrected = cv2.warpPerspective(
            image,
            transform,
            (target_width, target_height),
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=(255, 255, 255),
        )
        return corrected, True
    return image, False


def _order_points(points: Any, np: Any) -> Any:
    ordered = np.zeros((4, 2), dtype="float32")
    sums = points.sum(axis=1)
    differences = np.diff(points, axis=1).reshape(-1)
    ordered[0] = points[np.argmin(sums)]
    ordered[2] = points[np.argmax(sums)]
    ordered[1] = points[np.argmin(differences)]
    ordered[3] = points[np.argmax(differences)]
    return ordered


def _deskew(gray: Any, cv2: Any, np: Any) -> tuple[Any, float]:
    inverted = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    coordinates = np.column_stack(np.where(inverted > 0))[:, ::-1]
    if len(coordinates) < 100:
        return gray, 0.0
    angle = float(cv2.minAreaRect(coordinates.astype("float32"))[-1])
    if angle < -45:
        angle = 90 + angle
    elif angle > 45:
        angle -= 90
    rotation = angle
    if abs(rotation) < 0.2 or abs(rotation) > 15:
        return gray, 0.0
    height, width = gray.shape[:2]
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), rotation, 1.0)
    corrected = cv2.warpAffine(
        gray,
        matrix,
        (width, height),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=255,
    )
    return corrected, rotation
