"""
gnome.camera
============
Free-fly camera for the G-NOME port.

Controls:
  WASD          — move forward/backward/strafe
  Q / E         — move down / up
  RMB + drag    — look around
  Scroll wheel  — adjust move speed
  ESC           — quit

Coordinate system:
  Panda3D is Z-up, Y-forward.  H=0 means looking in +Y (into the scene).
  The camera starts looking in +Y (H=0) from behind the scene centre.
"""

from panda3d.core import WindowProperties, Point3


class FreeFlyCamera:

    MOVE_SPEED  = 200.0   # units per second (auto-scaled to scene size)
    LOOK_SPEED  = 0.15    # degrees per pixel
    SPEED_SCALE = 1.3     # multiplier per scroll tick

    def __init__(self, base, scene_center=None, scene_radius=None):
        """
        base         : ShowBase instance
        scene_center : Point3 — look-at target (computed from scene bounds)
        scene_radius : float  — used to set initial camera distance
        """
        self.base       = base
        self.move_speed = self.MOVE_SPEED
        self.mouse_down = False
        self._pitch     = -20.0   # slight downward tilt
        self._yaw       = 0.0     # H=0 → looking in +Y (toward scene)

        base.disableMouse()
        cam = base.camera

        # Position camera to see the whole scene
        if scene_center is not None and scene_radius is not None:
            cx, cy, cz = scene_center.x, scene_center.y, scene_center.z
            dist = max(scene_radius * 2.5, 50.0)
            self.move_speed = max(scene_radius * 0.5, self.MOVE_SPEED)
            # Place camera behind and above the scene centre (in -Y, +Z)
            cam.setPos(cx, cy - dist, cz + dist * 0.4)
            # Look toward scene centre
            cam.lookAt(scene_center)
            # Read back HPR so our yaw/pitch track correctly
            self._yaw   = cam.getH()
            self._pitch = cam.getP()
        else:
            cam.setPos(0, -300, 150)
            cam.setHpr(self._yaw, self._pitch, 0)

        # Key bindings
        self._keys = {k: False for k in ('w', 's', 'a', 'd', 'q', 'e')}
        for k in self._keys:
            base.accept(k,          self._key_down, [k])
            base.accept(k + '-up',  self._key_up,   [k])

        base.accept('escape',      self._quit)
        base.accept('wheel_up',    self._speed_up)
        base.accept('wheel_down',  self._speed_down)
        base.accept('mouse3',      self._rmb_down)
        base.accept('mouse3-up',   self._rmb_up)

        base.taskMgr.add(self._update, 'FreeFlyCamera')

    # ------------------------------------------------------------------
    def _key_down(self, k): self._keys[k] = True
    def _key_up(self,   k): self._keys[k] = False
    def _speed_up(self):    self.move_speed *= self.SPEED_SCALE
    def _speed_down(self):  self.move_speed /= self.SPEED_SCALE

    def _quit(self):
        import sys
        sys.exit()

    def _rmb_down(self):
        self.mouse_down = True
        props = WindowProperties()
        props.setCursorHidden(True)
        self.base.win.requestProperties(props)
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

        # Mouse look (RMB held)
        if self.mouse_down and self.base.mouseWatcherNode.hasMouse():
            m  = self.base.mouseWatcherNode.getMouse()
            mx, my = m.x, m.y
            if hasattr(self, '_last_mx'):
                dx = (mx - self._last_mx) * self.base.win.getXSize() * 0.5
                dy = (my - self._last_my) * self.base.win.getYSize() * 0.5
                self._yaw   -= dx * self.LOOK_SPEED
                self._pitch += dy * self.LOOK_SPEED
                self._pitch  = max(-89.0, min(89.0, self._pitch))
            self._last_mx = mx
            self._last_my = my
            cam.setHpr(self._yaw, self._pitch, 0)

        # Movement (camera-relative)
        spd = self.move_speed * dt
        k   = self._keys
        if k['w']: cam.setY(cam,  spd)
        if k['s']: cam.setY(cam, -spd)
        if k['a']: cam.setX(cam, -spd)
        if k['d']: cam.setX(cam,  spd)
        if k['e']: cam.setZ(cam,  spd)
        if k['q']: cam.setZ(cam, -spd)

        return task.cont
