using System;
using System.Collections.Generic;
using System.Threading;

namespace FreeHandCua {
  public static partial class Win32 {
    public static void SystemMove(IntPtr h, int sx, int sy) {
      RequireForeground(h);
      SetCursorPos(sx, sy);
    }

    public static void SystemDrag(IntPtr h, int sx, int sy, int ex, int ey, string[] mods) {
      RequireForeground(h);
      SetCursorPos(sx, sy);
      Thread.Sleep(25);
      List<int> down = new List<int>();
      if (mods != null) foreach (string name in mods) { int m = ModifierVk(name); if (m != 0) { down.Add(m); KeyDown(m); } }
      mouse_event(0x0002u, 0, 0, 0, UIntPtr.Zero);
      for (int i = 1; i <= 12; i++) {
        SetCursorPos(sx + (ex - sx) * i / 12, sy + (ey - sy) * i / 12);
        Thread.Sleep(15);
      }
      Thread.Sleep(40);
      mouse_event(0x0004u, 0, 0, 0, UIntPtr.Zero);
      for (int i = down.Count - 1; i >= 0; i--) KeyUp(down[i]);
    }

    public static void PostDrag(IntPtr h, int sx, int sy, int ex, int ey, string[] mods) {
      POINT a = new POINT(); a.X = sx; a.Y = sy; ScreenToClient(h, ref a);
      POINT b = new POINT(); b.X = ex; b.Y = ey; ScreenToClient(h, ref b);
      PostMods(h, mods, true);
      PostMessage(h, 0x0201u, new IntPtr(1), MakeLParam(a.X, a.Y));
      for (int i = 1; i <= 12; i++) {
        int x = a.X + (b.X - a.X) * i / 12, y = a.Y + (b.Y - a.Y) * i / 12;
        PostMessage(h, 0x0200u, new IntPtr(1), MakeLParam(x, y));
        Thread.Sleep(15);
      }
      PostMessage(h, 0x0202u, IntPtr.Zero, MakeLParam(b.X, b.Y));
      PostMods(h, mods, false);
    }

    static int WheelDelta(string direction, int amount) {
      int d = 120 * Math.Max(1, amount);
      string dir = (direction ?? "down").ToLowerInvariant();
      if (dir == "up" || dir == "right") return d;
      return -d;
    }

    public static void PostScroll(IntPtr h, int sx, int sy, string direction, int amount) {
      string dir = (direction ?? "down").ToLowerInvariant();
      int delta = WheelDelta(dir, amount);
      int wp = (delta & 0xFFFF) << 16;
      uint msg = (dir == "left" || dir == "right") ? 0x020Eu : 0x020Au;
      PostMessage(h, msg, new IntPtr(wp), MakeLParam(sx, sy));
    }

    public static void SystemScroll(IntPtr h, int sx, int sy, string direction, int amount) {
      RequireForeground(h);
      SetCursorPos(sx, sy);
      Thread.Sleep(20);
      string dir = (direction ?? "down").ToLowerInvariant();
      int delta = WheelDelta(dir, amount);
      for (int i = 0; i < Math.Max(1, amount); i++) {
        if (dir == "left" || dir == "right") mouse_event(0x01000u, 0, 0, delta, UIntPtr.Zero);
        else mouse_event(0x0800u, 0, 0, delta, UIntPtr.Zero);
        Thread.Sleep(30);
      }
    }
  }
}
