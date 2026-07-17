"""Small dependency-free 3D math helpers used by robot kinematics."""

from __future__ import annotations

import math
from typing import Sequence

from .model import Quaternion, Vector3

Matrix3 = tuple[Vector3, Vector3, Vector3]


def identity3() -> Matrix3:
    return ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


def add(a: Vector3, b: Vector3) -> Vector3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def subtract(a: Vector3, b: Vector3) -> Vector3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def scale(a: Vector3, factor: float) -> Vector3:
    return (a[0] * factor, a[1] * factor, a[2] * factor)


def dot(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(left * right for left, right in zip(a, b, strict=True))


def norm(a: Sequence[float]) -> float:
    return math.sqrt(dot(a, a))


def cross(a: Vector3, b: Vector3) -> Vector3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def mat_vec(matrix: Matrix3, vector: Vector3) -> Vector3:
    return tuple(dot(row, vector) for row in matrix)  # type: ignore[return-value]


def mat_mul(left: Matrix3, right: Matrix3) -> Matrix3:
    columns = tuple(zip(*right, strict=True))
    return tuple(
        tuple(dot(row, column) for column in columns) for row in left
    )  # type: ignore[return-value]


def axis_angle(axis: Vector3, angle: float) -> Matrix3:
    x, y, z = axis
    cosine = math.cos(angle)
    sine = math.sin(angle)
    one_minus = 1.0 - cosine
    return (
        (
            cosine + x * x * one_minus,
            x * y * one_minus - z * sine,
            x * z * one_minus + y * sine,
        ),
        (
            y * x * one_minus + z * sine,
            cosine + y * y * one_minus,
            y * z * one_minus - x * sine,
        ),
        (
            z * x * one_minus - y * sine,
            z * y * one_minus + x * sine,
            cosine + z * z * one_minus,
        ),
    )


def quaternion_to_matrix(quaternion: Quaternion) -> Matrix3:
    x, y, z, w = quaternion
    return (
        (1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)),
        (2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)),
        (2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)),
    )


def matrix_to_quaternion(matrix: Matrix3) -> Quaternion:
    trace = matrix[0][0] + matrix[1][1] + matrix[2][2]
    if trace > 0.0:
        scale_value = math.sqrt(trace + 1.0) * 2.0
        w = 0.25 * scale_value
        x = (matrix[2][1] - matrix[1][2]) / scale_value
        y = (matrix[0][2] - matrix[2][0]) / scale_value
        z = (matrix[1][0] - matrix[0][1]) / scale_value
    elif matrix[0][0] > matrix[1][1] and matrix[0][0] > matrix[2][2]:
        scale_value = math.sqrt(1.0 + matrix[0][0] - matrix[1][1] - matrix[2][2]) * 2.0
        w = (matrix[2][1] - matrix[1][2]) / scale_value
        x = 0.25 * scale_value
        y = (matrix[0][1] + matrix[1][0]) / scale_value
        z = (matrix[0][2] + matrix[2][0]) / scale_value
    elif matrix[1][1] > matrix[2][2]:
        scale_value = math.sqrt(1.0 + matrix[1][1] - matrix[0][0] - matrix[2][2]) * 2.0
        w = (matrix[0][2] - matrix[2][0]) / scale_value
        x = (matrix[0][1] + matrix[1][0]) / scale_value
        y = 0.25 * scale_value
        z = (matrix[1][2] + matrix[2][1]) / scale_value
    else:
        scale_value = math.sqrt(1.0 + matrix[2][2] - matrix[0][0] - matrix[1][1]) * 2.0
        w = (matrix[1][0] - matrix[0][1]) / scale_value
        x = (matrix[0][2] + matrix[2][0]) / scale_value
        y = (matrix[1][2] + matrix[2][1]) / scale_value
        z = 0.25 * scale_value
    result = (x, y, z, w)
    length = norm(result)
    normalized = tuple(value / length for value in result)
    if normalized[3] < 0.0:
        normalized = tuple(-value for value in normalized)
    return normalized  # type: ignore[return-value]


def quaternion_multiply(left: Quaternion, right: Quaternion) -> Quaternion:
    lx, ly, lz, lw = left
    rx, ry, rz, rw = right
    return (
        lw * rx + lx * rw + ly * rz - lz * ry,
        lw * ry - lx * rz + ly * rw + lz * rx,
        lw * rz + lx * ry - ly * rx + lz * rw,
        lw * rw - lx * rx - ly * ry - lz * rz,
    )


def orientation_error(current: Quaternion, target: Quaternion) -> Vector3:
    inverse_current: Quaternion = (-current[0], -current[1], -current[2], current[3])
    error = quaternion_multiply(target, inverse_current)
    if error[3] < 0.0:
        error = tuple(-value for value in error)  # type: ignore[assignment]
    vector: Vector3 = (error[0], error[1], error[2])
    vector_norm = norm(vector)
    if vector_norm < 1e-12:
        return (0.0, 0.0, 0.0)
    angle = 2.0 * math.atan2(vector_norm, max(0.0, error[3]))
    return scale(vector, angle / vector_norm)


def solve_linear(matrix: list[list[float]], vector: list[float]) -> list[float]:
    size = len(vector)
    augmented = [row[:] + [vector[index]] for index, row in enumerate(matrix)]
    for column in range(size):
        pivot = max(range(column, size), key=lambda row: abs(augmented[row][column]))
        if abs(augmented[pivot][column]) < 1e-14:
            raise ArithmeticError("singular matrix")
        augmented[column], augmented[pivot] = augmented[pivot], augmented[column]
        divisor = augmented[column][column]
        augmented[column] = [value / divisor for value in augmented[column]]
        for row in range(size):
            if row == column:
                continue
            factor = augmented[row][column]
            if factor == 0.0:
                continue
            augmented[row] = [
                value - factor * pivot_value
                for value, pivot_value in zip(augmented[row], augmented[column], strict=True)
            ]
    return [augmented[index][-1] for index in range(size)]
