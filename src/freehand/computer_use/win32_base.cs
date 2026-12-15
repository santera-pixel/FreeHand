using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;

namespace FreeHandCua {
  public static partial class Win32 {
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
    [StructLayout(LayoutKind.Sequential)] public struct GUITHREADINFO {
      public int cbSize; public uint flags; public IntPtr hwndActive, hwndFocus, hwndCapture, hwndMenuOwner,
        hwndMoveSize, hwndCaret; public RECT rcCaret;
    }
    [DllImport("user32.dll")] static extern bool EnumWindows(EnumWindowsProc cb, IntPtr lParam);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool IsWindow(IntPtr hWnd);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr hWnd, StringBuilder sb, int max);
    [DllImport("user32.dll")] static extern int GetWindowTextLength(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT r);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr hWnd, uint flags);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr hWnd);
    [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr hWnd, int cmd);
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] static extern bool BringWindowToTop(IntPtr hWnd);
    [DllImport("user32.dll")] static extern bool ScreenToClient(IntPtr hWnd, ref POINT p);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern bool PostMessage(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")] static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] static extern bool GetGUIThreadInfo(uint idThread, ref GUITHREADINFO info);
    [DllImport("user32.dll")] static extern void mouse_event(uint flags, uint dx, uint dy, int data, UIntPtr extra);
    [DllImport("user32.dll")] static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
    [DllImport("user32.dll")] static extern bool PrintWindow(IntPtr hWnd, IntPtr hdc, uint flags);
    [DllImport("dwmapi.dll")] static extern int DwmGetWindowAttribute(IntPtr hWnd, int attr, out int val, int size);
    [DllImport("user32.dll")] static extern IntPtr SetThreadDpiAwarenessContext(IntPtr ctx);
    [DllImport("user32.dll")] static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);
    [DllImport("user32.dll")] static extern void SwitchToThisWindow(IntPtr hWnd, bool altTab);
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();

    static Win32() {
      try { SetThreadDpiAwarenessContext(new IntPtr(-4)); } catch { }
    }

    public static IntPtr Handle(long value) { return new IntPtr(value); }

    public static IntPtr[] TopWindows() {
      List<IntPtr> found = new List<IntPtr>();
      EnumWindows(delegate(IntPtr h, IntPtr l) {
        if (!IsWindowVisible(h) || GetWindowTextLength(h) == 0) return true;
        int cloaked = 0;
        try { if (DwmGetWindowAttribute(h, 14, out cloaked, 4) == 0 && cloaked != 0) return true; } catch { }
        RECT r;
        if (!GetWindowRect(h, out r)) return true;
        if (r.Right - r.Left < 60 || r.Bottom - r.Top < 40) return true;
        found.Add(h);
        return true;
      }, IntPtr.Zero);
      return found.ToArray();
    }

    public static string Title(IntPtr h) {
      int n = GetWindowTextLength(h);
      StringBuilder sb = new StringBuilder(n + 2);
      GetWindowText(h, sb, sb.Capacity);
      return sb.ToString();
    }

    public static int Pid(IntPtr h) { uint pid; GetWindowThreadProcessId(h, out pid); return (int)pid; }

    public static int[] Rect(IntPtr h) {
      RECT r;
      if (!GetWindowRect(h, out r)) return null;
      return new int[] { r.Left, r.Top, r.Right, r.Bottom };
    }

    public static bool Minimized(IntPtr h) { return IsIconic(h); }

    public static bool IsForeground(IntPtr h) {
      IntPtr fg = GetForegroundWindow();
      if (fg == h) return true;
      IntPtr a = GetAncestor(fg, 2), b = GetAncestor(h, 2);
      return a == b && a != IntPtr.Zero;
    }

    public static string Check(IntPtr h, int[] expected) {
      if (!IsWindow(h)) return "WINDOW_NOT_FOUND: the window is no longer open";
      if (expected != null && expected.Length == 4) {
        RECT r;
        if (!GetWindowRect(h, out r)) return "WINDOW_NOT_FOUND: the window is no longer open";
        if (r.Left != expected[0] || r.Top != expected[1] || r.Right != expected[2] || r.Bottom != expected[3])
          return "WINDOW_CHANGED: the window moved or resized; run `freehand cua see` again";
      }
      return "";
    }

    public static bool Activate(IntPtr h) {
      if (IsIconic(h)) ShowWindow(h, 9);
      ShowWindow(h, 5);
      uint pid = 0;
      uint fg = GetWindowThreadProcessId(GetForegroundWindow(), out pid);
      uint target = GetWindowThreadProcessId(h, out pid);
      uint self = GetCurrentThreadId();
      bool a1 = fg != 0 && fg != self && AttachThreadInput(self, fg, true);
      bool a2 = target != 0 && target != self && AttachThreadInput(self, target, true);
      try {
        BringWindowToTop(h);
        SetForegroundWindow(h);
        if (!IsForeground(h)) SwitchToThisWindow(h, true);
      } finally {
        if (a2) AttachThreadInput(self, target, false);
        if (a1) AttachThreadInput(self, fg, false);
      }
      return IsForeground(h);
    }

    public static bool Print(IntPtr h, IntPtr hdc, uint flags) { return PrintWindow(h, hdc, flags); }

    static IntPtr MakeLParam(int x, int y) { return new IntPtr(((y & 0xFFFF) << 16) | (x & 0xFFFF)); }

    static IntPtr FocusWindow(IntPtr h) {
      uint pid;
      uint thread = GetWindowThreadProcessId(h, out pid);
      GUITHREADINFO info = new GUITHREADINFO();
      info.cbSize = Marshal.SizeOf(typeof(GUITHREADINFO));
      if (GetGUIThreadInfo(thread, ref info) && info.hwndFocus != IntPtr.Zero) return info.hwndFocus;
      return h;
    }

    static int ModifierVk(string name) {
      switch ((name ?? "").ToLowerInvariant()) {
        case "ctrl": case "control": return 0x11;
        case "alt": return 0x12;
        case "shift": return 0x10;
        case "win": case "meta": case "cmd": case "super": return 0x5B;
        default: return 0;
      }
    }

    static int Vk(string key) {
      string k = (key ?? "").Trim().ToLowerInvariant();
      if (k.Length == 1) {
        char c = char.ToUpperInvariant(k[0]);
        if ((c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9')) return (int)c;
      }
      switch (k) {
        case "enter": case "return": return 0x0D;
        case "esc": case "escape": return 0x1B;
        case "tab": return 0x09;
        case "space": return 0x20;
        case "backspace": case "back": return 0x08;
        case "delete": case "del": return 0x2E;
        case "insert": case "ins": return 0x2D;
        case "home": return 0x24;
        case "end": return 0x23;
        case "pageup": case "pgup": return 0x21;
        case "pagedown": case "pgdn": return 0x22;
        case "left": case "arrowleft": return 0x25;
        case "up": case "arrowup": return 0x26;
        case "right": case "arrowright": return 0x27;
        case "down": case "arrowdown": return 0x28;
        case "win": case "meta": return 0x5B;
        case "plus": return 0xBB; case "minus": return 0xBD; case "comma": return 0xBC;
        case "period": return 0xBE; case "slash": return 0xBF; case "semicolon": return 0xBA;
      }
      if (k.Length >= 2 && k[0] == 'f') {
        int n;
        if (int.TryParse(k.Substring(1), out n) && n >= 1 && n <= 24) return 0x6F + n;
      }
      throw new InvalidOperationException("INVALID_ARGUMENT: unknown key '" + key + "'");
    }

    static string[] Combo(string combo) {
      string[] raw = (combo ?? "").Split('+');
      for (int i = 0; i < raw.Length; i++) raw[i] = raw[i].Trim();
      return raw;
    }
  }
}
