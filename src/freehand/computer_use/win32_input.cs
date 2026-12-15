using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Threading;

namespace FreeHandCua {
  public static partial class Win32 {
    [StructLayout(LayoutKind.Sequential)] struct KEYBDINPUT {
      public ushort wVk, wScan; public uint dwFlags, time; public IntPtr dwExtraInfo;
    }
    [StructLayout(LayoutKind.Sequential)] struct MOUSEINPUT {
      public int dx, dy; public uint mouseData, dwFlags, time; public IntPtr dwExtraInfo;
    }
    [StructLayout(LayoutKind.Explicit)] struct INPUTUNION {
      [FieldOffset(0)] public MOUSEINPUT mi; [FieldOffset(0)] public KEYBDINPUT ki;
    }
    [StructLayout(LayoutKind.Sequential)] struct INPUT { public uint type; public INPUTUNION u; }
    [DllImport("user32.dll", SetLastError = true)] static extern uint SendInput(uint n, INPUT[] inputs, int size);

    static void RequireForeground(IntPtr h) {
      if (!IsForeground(h)) throw new InvalidOperationException("FOREGROUND_REQUIRED: the target window is not in the foreground; bring it forward or ask the person");
    }

    static void PostKeyMsg(IntPtr h, int vk, bool down) {
      PostMessage(h, down ? 0x0100u : 0x0101u, new IntPtr(vk), new IntPtr(1));
    }

    static void KeyDown(int vk) { keybd_event((byte)vk, 0, 0, UIntPtr.Zero); }
    static void KeyUp(int vk) { keybd_event((byte)vk, 0, 2, UIntPtr.Zero); }

    public static void PostKey(IntPtr h, string combo, int repeat) {
      string[] parts = Combo(combo);
      IntPtr focus = FocusWindow(h);
      List<int> mods = new List<int>();
      for (int i = 0; i < parts.Length - 1; i++) { int m = ModifierVk(parts[i]); if (m != 0) mods.Add(m); }
      int vk = Vk(parts[parts.Length - 1]);
      foreach (int m in mods) PostKeyMsg(focus, m, true);
      for (int n = 0; n < Math.Max(1, repeat); n++) { PostKeyMsg(focus, vk, true); PostKeyMsg(focus, vk, false); }
      for (int i = mods.Count - 1; i >= 0; i--) PostKeyMsg(focus, mods[i], false);
    }

    public static void SystemKey(IntPtr h, string combo, int repeat) {
      RequireForeground(h);
      string[] parts = Combo(combo);
      List<int> mods = new List<int>();
      for (int i = 0; i < parts.Length - 1; i++) { int m = ModifierVk(parts[i]); if (m != 0) mods.Add(m); }
      int vk = Vk(parts[parts.Length - 1]);
      foreach (int m in mods) KeyDown(m);
      for (int n = 0; n < Math.Max(1, repeat); n++) { KeyDown(vk); Thread.Sleep(15); KeyUp(vk); Thread.Sleep(15); }
      for (int i = mods.Count - 1; i >= 0; i--) KeyUp(mods[i]);
    }

    static void PostMods(IntPtr h, string[] mods, bool down) {
      if (mods == null) return;
      IntPtr focus = FocusWindow(h);
      if (down) { foreach (string name in mods) { int m = ModifierVk(name); if (m != 0) PostKeyMsg(focus, m, true); } }
      else { for (int i = mods.Length - 1; i >= 0; i--) { int m = ModifierVk(mods[i]); if (m != 0) PostKeyMsg(focus, m, false); } }
    }

    static uint MouseDownFlag(string button) {
      switch ((button ?? "left").ToLowerInvariant()) {
        case "right": return 0x0008; case "middle": return 0x0020; default: return 0x0002;
      }
    }
    static uint MouseUpFlag(string button) {
      switch ((button ?? "left").ToLowerInvariant()) {
        case "right": return 0x0010; case "middle": return 0x0040; default: return 0x0004;
      }
    }

    public static void SystemClick(IntPtr h, int sx, int sy, string button, int count, string[] mods) {
      RequireForeground(h);
      SetCursorPos(sx, sy);
      Thread.Sleep(25);
      List<int> down = new List<int>();
      if (mods != null) foreach (string name in mods) { int m = ModifierVk(name); if (m != 0) { down.Add(m); KeyDown(m); } }
      uint df = MouseDownFlag(button), uf = MouseUpFlag(button);
      for (int i = 0; i < Math.Max(1, count); i++) {
        mouse_event(df, 0, 0, 0, UIntPtr.Zero); Thread.Sleep(30);
        mouse_event(uf, 0, 0, 0, UIntPtr.Zero); Thread.Sleep(45);
      }
      for (int i = down.Count - 1; i >= 0; i--) KeyUp(down[i]);
    }

    public static void PostClick(IntPtr h, int sx, int sy, string button, int count, string[] mods) {
      string b = (button ?? "left").ToLowerInvariant();
      POINT p = new POINT(); p.X = sx; p.Y = sy;
      ScreenToClient(h, ref p);
      IntPtr lp = MakeLParam(p.X, p.Y);
      uint downMsg, upMsg, downWp;
      if (b == "right") { downMsg = 0x0204; upMsg = 0x0205; downWp = 2; }
      else if (b == "middle") { downMsg = 0x0207; upMsg = 0x0208; downWp = 0x10; }
      else { downMsg = 0x0201; upMsg = 0x0202; downWp = 1; }
      PostMods(h, mods, true);
      for (int i = 0; i < Math.Max(1, count); i++) {
        PostMessage(h, downMsg, new IntPtr((long)downWp), lp); Thread.Sleep(20);
        PostMessage(h, upMsg, IntPtr.Zero, lp); Thread.Sleep(35);
      }
      PostMods(h, mods, false);
    }

    public static void PostText(IntPtr h, string text) {
      IntPtr focus = FocusWindow(h);
      for (int i = 0; i < text.Length; i++) {
        int code = text[i];
        if (code == 10) code = 13;
        PostMessage(focus, 0x0102u, new IntPtr(code), new IntPtr(1));
        Thread.Sleep(4);
      }
    }

    public static void SystemText(IntPtr h, string text) {
      RequireForeground(h);
      List<INPUT> list = new List<INPUT>();
      for (int i = 0; i < text.Length; i++) {
        INPUT down = new INPUT(); down.type = 1; down.u.ki.wScan = (ushort)text[i]; down.u.ki.dwFlags = 4;
        INPUT up = new INPUT(); up.type = 1; up.u.ki.wScan = (ushort)text[i]; up.u.ki.dwFlags = 6;
        list.Add(down); list.Add(up);
      }
      if (list.Count == 0) return;
      SendInput((uint)list.Count, list.ToArray(), Marshal.SizeOf(typeof(INPUT)));
    }
  }
}
