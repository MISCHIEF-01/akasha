# Arch packages (AUR)

Two packages, both installing the `akasha` command:

- `akasha`: the tagged release, built from GitHub's tarball of `v$pkgver`.
- `akasha-git`: the latest commit on the default branch.

Both build a wheel with `python -m build --wheel --no-isolation`, install it with `python -m installer`, and
put the license and README under `/usr/share`. `check()` only confirms the package imports and reads its
config; the real suite needs a pty and `pyte`, so it runs in the repo, not in makepkg.

## Publishing (once the repo is public)

The AUR keeps each package in its own git repo. These directories are the source of truth; copy them over.

```sh
# first time: an AUR account with your SSH key, then
git clone ssh://aur@aur.archlinux.org/akasha.git aur-akasha
cp packaging/arch/akasha/PKGBUILD aur-akasha/
cd aur-akasha
updpkgsums                          # real sha256 of the release tarball, in place of SKIP
makepkg --printsrcinfo > .SRCINFO
makepkg -si                         # build and install it once yourself
git add PKGBUILD .SRCINFO && git commit -m "akasha 0.9.0" && git push
```

The `-git` package is the same, minus `updpkgsums` (its source is the repo itself).

## A new release

1. Bump `version` in `pyproject.toml` (and `__version__` in `akasha/__init__.py`), tag `vX.Y.Z`, push the tag.
2. In `akasha/PKGBUILD`: set `pkgver`, reset `pkgrel=1`, run `updpkgsums`, regenerate `.SRCINFO`.
3. Copy both files to the AUR repo and push. The `-git` package needs nothing: its version follows the tags.
