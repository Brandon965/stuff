"""
install_deps.py - Download and install dependencies for VS Upscale WebUI on Windows.

This script will:
1. Check for and optionally install VapourSynth (includes vspipe)
2. Check for and optionally install FFmpeg
3. Install vs-mlrt Python package with required backends
4. Optionally download AMD MIGraphX drivers

Run: python install_deps.py
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

IS_WIN = os.name == "nt"
BASE = Path(__file__).parent.resolve()

# Colors for terminal output
class Colors:
    HEADER = "\033[95m" if sys.stdout.isatty() else ""
    OKBLUE = "\033[94m" if sys.stdout.isatty() else ""
    OKCYAN = "\033[96m" if sys.stdout.isatty() else ""
    OKGREEN = "\033[92m" if sys.stdout.isatty() else ""
    WARNING = "\033[93m" if sys.stdout.isatty() else ""
    FAIL = "\033[91m" if sys.stdout.isatty() else ""
    ENDC = "\033[0m" if sys.stdout.isatty() else ""
    BOLD = "\033[1m" if sys.stdout.isatty() else ""

def print_header(msg):
    print(f"{Colors.HEADER}{Colors.BOLD}\n{'='*60}\n{msg}\n{'='*60}{Colors.ENDC}")

def print_success(msg):
    print(f"{Colors.OKGREEN}✓ {msg}{Colors.ENDC}")

def print_warning(msg):
    print(f"{Colors.WARNING}⚠ {msg}{Colors.ENDC}")

def print_error(msg):
    print(f"{Colors.FAIL}✗ {msg}{Colors.ENDC}")

def print_info(msg):
    print(f"{Colors.OKBLUE}ℹ {msg}{Colors.ENDC}")

def check_python():
    """Check Python version."""
    print_header("Checking Python")
    version = sys.version_info
    print_info(f"Python {version.major}.{version.minor}.{version.micro}")

    if version < (3, 10):
        print_error("Python 3.10+ is required!")
        return False

    print_success("Python version OK")
    return True

def check_vapoursynth():
    """Check if VapourSynth is installed."""
    print_header("Checking VapourSynth")

    try:
        import vapoursynth as vs
        core = vs.core
        print_success(f"VapourSynth found: {core.version()}")

        # Check for vspipe
        vspipe = shutil.which("vspipe")
        if vspipe:
            print_success(f"vspipe found at: {vspipe}")
            return True, vspipe
        else:
            print_warning("vspipe not found in PATH")
            return True, None

    except ImportError:
        print_error("VapourSynth is not installed")
        return False, None

def check_ffmpeg():
    """Check if FFmpeg is installed."""
    print_header("Checking FFmpeg")

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        try:
            result = subprocess.run([ffmpeg, "-version"], capture_output=True, text=True, timeout=5)
            version_line = result.stdout.split("\n")[0]
            print_success(f"FFmpeg found: {version_line}")
            return True, ffmpeg
        except Exception:
            pass

    print_error("FFmpeg is not installed or not in PATH")
    return False, None

def check_vsmlrt():
    """Check if vs-mlrt is installed."""
    print_header("Checking vs-mlrt")

    try:
        import vsmlrt
        print_success(f"vs-mlrt found at: {getattr(vsmlrt, '__file__', 'unknown')}")

        # Check available backends
        backends = []
        for backend in ["MIGX", "ORT_DML", "NCNN_VK", "ORT_CUDA", "TRT"]:
            if hasattr(vsmlrt.Backend, backend):
                backends.append(backend)

        if backends:
            print_success(f"Available backends: {', '.join(backends)}")
        else:
            print_warning("No GPU backends detected")

        return True

    except ImportError:
        print_error("vs-mlrt is not installed")
        return False

def install_vapoursynth():
    """Install VapourSynth via pip."""
    print_header("Installing VapourSynth")

    print_info("Installing VapourSynth and plugins via pip...")

    packages = [
        "vapoursynth",
        "bestsource",
        "lsmas",
        "ffms2",
    ]

    for pkg in packages:
        try:
            print_info(f"Installing {pkg}...")
            subprocess.run([sys.executable, "-m", "pip", "install", pkg], check=True)
            print_success(f"{pkg} installed successfully")
        except subprocess.CalledProcessError as e:
            print_warning(f"Failed to install {pkg}: {e}")

    return True

def install_ffmpeg_windows():
    """Download and install FFmpeg for Windows."""
    print_header("Installing FFmpeg")

    if not IS_WIN:
        print_warning("This function is for Windows only")
        return False

    print_info("Downloading FFmpeg...")

    # Using gyan.dev builds (popular choice for Windows)
    ffmpeg_url = "https://github.com/GyanD/codexffmpeg/releases/download/7.1/ffmpeg-7.1-full_build.zip"

    temp_dir = Path(tempfile.gettempdir()) / "vs_upscale_install"
    temp_dir.mkdir(exist_ok=True)

    zip_path = temp_dir / "ffmpeg.zip"
    extract_dir = temp_dir / "ffmpeg"

    try:
        print_info(f"Downloading from: {ffmpeg_url}")
        urllib.request.urlretrieve(ffmpeg_url, zip_path)
        print_success("Download complete")

        print_info("Extracting FFmpeg...")
        with zipfile.ZipFile(zip_path, 'r') as zip_ref:
            zip_ref.extractall(extract_dir)

        # Find the bin directory
        bin_dir = None
        for item in extract_dir.iterdir():
            if item.is_dir() and (item / "bin").exists():
                bin_dir = item / "bin"
                break

        if bin_dir:
            ffmpeg_exe = bin_dir / "ffmpeg.exe"
            ffprobe_exe = bin_dir / "ffprobe.exe"

            if ffmpeg_exe.exists():
                print_success(f"FFmpeg extracted to: {bin_dir}")
                print_info(f"Add this to your PATH: {bin_dir}")
                print_info("Or set it in the WebUI Settings under 'ffmpeg' path")

                # Copy to project directory for convenience
                local_bin = BASE / "bin"
                local_bin.mkdir(exist_ok=True)
                shutil.copy2(ffmpeg_exe, local_bin / "ffmpeg.exe")
                if ffprobe_exe.exists():
                    shutil.copy2(ffprobe_exe, local_bin / "ffprobe.exe")

                print_success(f"Copied to project bin folder: {local_bin}")
                return True

        print_error("Could not find FFmpeg executable in archive")
        return False

    except Exception as e:
        print_error(f"Failed to install FFmpeg: {e}")
        return False
    finally:
        # Cleanup
        if zip_path.exists():
            zip_path.unlink()

def install_vsmlrt():
    """Install vs-mlrt and dependencies."""
    print_header("Installing vs-mlrt")

    packages = [
        "vs-mlrt",
        "onnxruntime",
        "numpy",
    ]

    for pkg in packages:
        try:
            print_info(f"Installing {pkg}...")
            subprocess.run([sys.executable, "-m", "pip", "install", pkg], check=True)
            print_success(f"{pkg} installed successfully")
        except subprocess.CalledProcessError as e:
            print_error(f"Failed to install {pkg}: {e}")
            return False

    # Optional: Install specific backend packages
    print_info("\nOptional backend packages:")
    print_info("- onnxruntime-directml (for DirectML on Windows)")
    print_info("- onnxruntime-gpu (for CUDA on NVIDIA)")
    print_info("- ncnn-vulkan (for Vulkan)")

    return True

def install_migraphx_info():
    """Provide information about installing MIGraphX for AMD GPUs."""
    print_header("AMD MIGraphX Information")

    if not IS_WIN:
        print_warning("MIGraphX on Windows requires ROCm/HIP support")
        print_info("Currently, AMD ROCm has limited Windows support")
        print_info("For best results on AMD GPUs on Windows, consider using:")
        print_info("  - DirectML backend (works with any DX12 GPU)")
        print_info("  - NCNN-Vulkan backend (works with Vulkan-capable GPUs)")

    print_info("\nFor Linux users with AMD GPUs:")
    print_info("1. Install ROCm: https://rocm.docs.amd.com/")
    print_info("2. Install MIGraphX: https://github.com/ROCmSoftwarePlatform/AMDMIGraphX")
    print_info("3. Set environment variables in WebUI Settings:")
    print_info("   - ROCM_PATH=/opt/rocm")
    print_info("   - HSA_OVERRIDE_GFX_VERSION=10.3.0 (adjust for your GPU)")

    print_info("\nFor Windows AMD GPU users:")
    print_info("Recommended: Use DirectML backend instead of MIGraphX")
    print_info("DirectML works with any DX12-compatible AMD GPU")

    return True

def generate_settings_template():
    """Generate a settings template."""
    print_header("Generating Settings Template")

    settings_file = BASE / "data" / "settings.json"
    settings_file.parent.mkdir(exist_ok=True)

    # Get paths
    vspipe_path = shutil.which("vspipe") or "vspipe"
    ffmpeg_path = shutil.which("ffmpeg") or "ffmpeg"

    # Check if we copied ffmpeg to local bin
    local_ffmpeg = BASE / "bin" / "ffmpeg.exe"
    if local_ffmpeg.exists():
        ffmpeg_path = str(local_ffmpeg)

    settings = {
        "vspipe": vspipe_path,
        "ffmpeg": ffmpeg_path,
        "models_dirs": [str(BASE / "models")],
        "output_dir": "",
        "output_suffix": " [upscaled]",
        "extra_path": "",
        "extra_env": ""
    }

    if not settings_file.exists():
        settings_file.write_text(json.dumps(settings, indent=2), encoding="utf-8")
        print_success(f"Settings file created: {settings_file}")
    else:
        print_info(f"Settings file already exists: {settings_file}")
        print_info("Current settings:")
        print(json.dumps(settings, indent=2))

    return True

def main():
    """Main installation routine."""
    print_header("VS Upscale WebUI - Dependency Installer")
    print_info("This script will check and install required dependencies")
    print_info("Platform:", platform.system(), platform.release())

    # Step 1: Check Python
    if not check_python():
        sys.exit(1)

    # Step 2: Check existing installations
    vs_installed, vspipe_path = check_vapoursynth()
    ffmpeg_installed, ffmpeg_path = check_ffmpeg()
    vsmlrt_installed = check_vsmlrt()

    # Step 3: Ask user what to install
    print_header("Installation Options")

    if not vs_installed:
        response = input("Install VapourSynth? (y/n): ").strip().lower()
        if response == 'y':
            install_vapoursynth()

    if not ffmpeg_installed and IS_WIN:
        response = input("\nInstall FFmpeg? (y/n): ").strip().lower()
        if response == 'y':
            install_ffmpeg_windows()

    if not vsmlrt_installed:
        response = input("\nInstall vs-mlrt? (y/n): ").strip().lower()
        if response == 'y':
            install_vsmlrt()

    # AMD MIGraphX info
    response = input("\nShow AMD MIGraphX installation info? (y/n): ").strip().lower()
    if response == 'y':
        install_migraphx_info()

    # Generate/update settings
    generate_settings_template()

    # Final status
    print_header("Installation Complete")

    vs_installed, _ = check_vapoursynth()
    ffmpeg_installed, _ = check_ffmpeg()
    vsmlrt_installed = check_vsmlrt()

    all_good = vs_installed and ffmpeg_installed and vsmlrt_installed

    if all_good:
        print_success("\nAll dependencies are installed!")
        print_info("You can now run the WebUI with: python app.py")
    else:
        print_warning("\nSome dependencies may still be missing.")
        print_info("Check the messages above and install manually if needed.")
        print_info("You can also set custom paths in the WebUI Settings.")

    print_info("\nNext steps:")
    print_info("1. Place your ONNX models in the 'models' folder")
    print_info("2. Run: python app.py")
    print_info("3. Open http://127.0.0.1:8787 in your browser")

if __name__ == "__main__":
    main()
