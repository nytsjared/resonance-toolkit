"""The rendered image's size and the camera's horizontal half angle, for every node and modifier that reads
`ViewSizeX` / `ViewSizeY` / `HalfFOV`.

* **Size in whole pixels.** Blender renders `(resolution x percentage) // 100`: 1923 x 1081 at 50 % is 961 x 540, not
  961.5 x 540.5. The hologram's dither is locked to the screen pixel, so half a pixel makes its grid beat.
* **Half angle from the sensor fit.** `Camera.angle_x` is the sensor-width angle. It is the horizontal one only when the
  width is the fitted side: AUTO portrait fits the sensor width to the height, VERTICAL fits the sensor height to it.
  Pixel aspect is taken as 1.
"""

import math


def pixels(scene):
    """(width, height) of the rendered image, whole pixels."""
    render = scene.render
    return (render.resolution_x * render.resolution_percentage // 100,
            render.resolution_y * render.resolution_percentage // 100)


def half_fov(scene):
    """The horizontal half angle of the scene camera, degrees; None without one."""
    camera = scene.camera if scene is not None else None
    if camera is None or camera.type != "CAMERA":
        return None
    data = camera.data
    width, height = pixels(scene)
    fit = data.sensor_fit
    if fit == "VERTICAL" or (fit == "AUTO" and height > width):
        sensor = data.sensor_height if fit == "VERTICAL" else data.sensor_width
        vertical = math.atan(sensor / (2.0 * data.lens))
        return math.degrees(math.atan(math.tan(vertical) * width / max(height, 1)))
    return math.degrees(math.atan(data.sensor_width / (2.0 * data.lens)))
