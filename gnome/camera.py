"""
gnome.camera
============
A simple free-fly camera controller for Panda3D.

  WASD          — move forward/backward/strafe
  Q / E         — move down / up
  Mouse (RMB)   — look around (hold right mouse button to capture)
  Scroll wheel  — adjust move speed
  ESC           — quit
"""

from panda3d.core import WindowProperties


class FreeFlyCamera:
    """
    Attach to a ShowBase instance.  Replaces Panda's default trackball with
    a free-fly first-person camera.
    """

    MOVE_SPEED  = 50.0    # units per second
    LOOK_SPEED  = 0.2     # degrees per pixel
    SPEED_SCALE = 1.2     # multiplier per scroll tick

    def __init__(self, base):
        self.base        = base
        self.move_speed  = self.MOVE_SPEED
        self.mouse_down  = False

        self._pitch = 0.0   # degrees, clamped ±89
        self._yaw   = 180.0 # degrees, start facing +Y (into the scene)

        base.disableMouse()
        cam = base.camera
        cam.setPos(0, -200, 80)
        cam.setHpr(self._yaw, self._pitch, 0)

        # Key state
        self._keys = {
            "w": False, "s": False,
            "a": False, "d": False,
            "q": False, "e": False,
        }
        for k in self._keys:
            base.accept(k,        self._key_down, [k])
            base.accept(k + "-up", self._key_up,  [k])

        base.accept("escape", self._quit)
        base.accept("wheel_up",   self._speed_up)
        base.accept("wheel_down", self._speed_down)

        # Mouse look: hold RMB
        base.accept("mouse3",    self._rmb_down)
        base.accept("mouse3-up", self._rmb_up)

        base.taskMgr.add(self._update, "FreeFlyCamera")

    # ------------------------------------------------------------------
    def _key_down(self, k): self._keys[k] = True
    def _key_up(self,   k): self._keys[k] = False
    def _quit(self):         import sys; sys.exit()
    def _speed_up(self):     self.move_speed *= self.SPEED_SCALE
    def _speed_down(self):   self.move_speed /= self.SPEED_SCALE

    def _rmb_down(self):
        self.mouse_down = True
        props = WindowProperties()
        props.setCursorHidden(True)
        self.base.win.requestProperties(props)
        # Record starting mouse position
        if self.base.mouseWatcherNode.hasMouse():
            m = self.base.mouseWatcherNode.getMouse()
            self._last_mx = m.x
            self._last_my = m.y

    def _rmb_up(self):
        self.mouse_down = False
        props = WindowProperties()
        props.setCursorHidden(False)
        self.base.win.requestProperties(props)

    # ------------------------------------------------------------------
    def _update(self, task):
        dt  = globalClock.getDt()  # noqa: F821
        cam = self.base.camera

        # Mouse look
        if self.mouse_down and self.base.mouseWatcherNode.hasMouse():
            m  = self.base.mouseWatcherNode.getMouse()
            mx, my = m.x, m.y
            if hasattr(self, "_last_mx"):
                dx = (mx - self._last_mx) * self.base.win.getXSize() * 0.5
                dy = (my - self._last_my) * self.base.win.getYSize() * 0.5
                self._yaw   -= dx * self.LOOK_SPEED
                self._pitch += dy * self.LOOK_SPEED
                self._pitch  = max(-89.0, min(89.0, self._pitch))
            self._last_mx = mx
            self._last_my = my
            cam.setHpr(self._yaw, self._pitch, 0)

        # Movement
        speed = self.move_speed * dt
        k = self._keys
        if k["w"]: cam.setY(cam,  speed)
        if k["s"]: cam.setY(cam, -speed)
        if k["a"]: cam.setX(cam, -speed)
        if k["d"]: cam.setX(cam,  speed)
        if k["e"]: cam.setZ(cam,  speed)
        if k["q"]: cam.setZ(cam, -speed)

        return task.cont
