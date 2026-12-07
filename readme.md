# music-colorwheel-visualizer

![GitHub stars](https://img.shields.io/github/stars/bonillamusic/music-colorwheel-visualizer?style=for-the-badge&logo=github) ![GitHub forks](https://img.shields.io/github/forks/bonillamusic/music-colorwheel-visualizer?style=for-the-badge&logo=github) ![GitHub issues](https://img.shields.io/github/issues/bonillamusic/music-colorwheel-visualizer?style=for-the-badge&logo=github) ![Last commit](https://img.shields.io/github/last-commit/bonillamusic/music-colorwheel-visualizer?style=for-the-badge&logo=github)

## 📑 Table of Contents

- [Description](#description)
- [Quick Start](#quick-start)
- [Project Structure](#project-structure)
- [Contributors](#contributors)
- [Contributing](#contributing)

## 📝 Description

Generates conical-gradient visualizers of MusicXML files using color wheels built in the OKLCH color space.

## ⚡ Quick Start

```bash

# 1. Clone the repository
git clone https://github.com/bonillamusic/music-colorwheel-visualizer.git

# See the Development Setup section below
```

## 📁 Project Structure

```
.
├── json
│   ├── 12tone-wheel-geometries.json
│   ├── 8tone-wheel-geometries.json
│   └── pitch-color-mapping.json
├── roadmap.md
├── run_tonal_wheel_12tone_v1.2.bat
├── run_tonal_wheel_8and12_v1.2.bat
├── run_tonal_wheel_8tone_v1.2.bat
└── scripts
    ├── conic_gradient.py
    ├── render_color_piano_roll_v2_5.py
    └── tonal_wheel_video_v1.1.py
```

## 👥 Contributing

Contributions are welcome! Here's the standard flow:

1. **Fork** the repository
2. **Clone** your fork: `git clone https://github.com/bonillamusic/music-colorwheel-visualizer.git`
3. **Branch**: `git checkout -b feature/your-feature`
4. **Commit**: `git commit -m 'feat: add some feature'`
5. **Push**: `git push origin feature/your-feature`
6. **Open** a pull request