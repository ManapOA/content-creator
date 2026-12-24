"""Season-wide art direction shared by the studio and generation pipeline."""

from enum import StrEnum


class AnimationStyle(StrEnum):
    label: str
    prompt: str

    def __new__(cls, key: str, label: str, prompt: str):
        item = str.__new__(cls, key)
        item._value_ = key
        item.label = label
        item.prompt = prompt
        return item

    AUTO = "auto", "Авто — по сюжету", ""
    ANIME = "anime", "Аниме", "Anime, fine ink lines, cel shading, expressive poses"
    CARTOON = "cartoon", "Мультфильм 2D", "2D cartoon, bold outlines, squash and stretch"
    THREE_D = "3d", "Мультфильм 3D", "Stylized 3D animation, rounded forms, soft cinematic lighting"
    HAND = "hand", "Рисованная классика", "Hand-drawn cel animation, painted backgrounds, fluid poses"
    WATERCOLOR = "watercolor", "Акварель", "Animated watercolor washes, paper grain, soft edges"
    COMIC = "comic", "Комикс", "Motion comic, ink shadows, halftone dots, dynamic foreshortening"
    CLAY = "clay", "Пластилиновая анимация", "Clay stop motion, sculpted textures, miniature sets"
    PAPER = "paper", "Бумажная перекладка", "Cut-paper animation, layered silhouettes, parallax"
    PIXEL = "pixel", "Пиксель-арт", "Pixel art animation, crisp sprite edges, limited palette"
    LOW_POLY = "low_poly", "Низкополигональная 3D", "Low-poly 3D animation, faceted shapes, flat shading"
    INK = "ink", "Тушь и графика", "Animated ink drawing, brush strokes, stark monochrome contrast"
    VECTOR = "vector", "Векторная анимация", "Flat vector animation, clean geometry, smooth motion"
