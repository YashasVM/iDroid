# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the shared IOSurface allocator without Android or a firmware image."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]


class SurfaceRamTest(unittest.TestCase):
    def test_first_fit_and_delayed_release(self):
        source = (ROOT / "kernel/iosurface.cpp").read_text()
        # Retain the production layout and allocator. Only the lock and property
        # payload are stand-ins. Model concurrent release by keeping dying slots.
        code = r"""
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <map>
#include <random>
#include <vector>
namespace shm { struct Lock {}; struct Hold { explicit Hold(Lock&) {} }; }
struct Props { uint64_t alloc_size; };
constexpr unsigned kMaxSurfaces = 128, kStatePage = 16384;
""" + source[source.index("struct Surface {"):source.index("// This process's mappings")] + r"""
""" + source[source.index("Surface* find("):source.index("// This process's mapping of surface")] + r"""
int main() {
  Table table{};
  g = &table;
  g->next_id = 1;
  std::map<uint64_t, uint64_t> ranges;
  std::vector<Surface*> live, retiring;
  std::mt19937 random(123);
  auto release = [&](Surface* s) {
    auto id = s->id;
    if (s->in_ram) {
      assert(ranges.erase(s->ram_at) == 1);
      free_ram(s);
    } else {
      s->id = 0;
    }
    assert(!find(id));
  };
  assert(!find(0));
  for (unsigned i = 0; i < 30000; ++i) {
    if (!retiring.empty() && random() % 5 == 0) {
      release(retiring.back());
      retiring.pop_back();
    }
    if (i > kMaxSurfaces && !live.empty() && (live.size() > 110 || random() % 2 == 0)) {
      auto pos = random() % live.size();
      Surface* s = live[pos];
      live.erase(live.begin() + pos);
      if (s->in_ram && random() % 3 == 0) {
        s->dying = true;
        assert(!find(s->id));
        retiring.push_back(s);
      } else {
        release(s);
      }
      continue;
    }
    const uint64_t size = 256 * kStatePage;
    const uint64_t len = (2 + random() % 12) * kStatePage;
    uint64_t expected = 0;
    for (auto [start, bytes] : ranges) {
      if (start - expected >= len) break;
      expected = start + bytes;
    }
    uint64_t at = 0;
    bool available = random() % 7 != 0, in_ram = available;
    uint32_t id = reserve_surface({len - kStatePage}, size, &at, &in_ram);
    if (live.size() + retiring.size() == kMaxSurfaces) {
      assert(!id);
      continue;
    }
    Surface* s = find(id);
    assert(s && s->refs == 1 && !s->on_gpu && s->in_ram == in_ram);
    assert(g->props[s - g->s].alloc_size == len - kStatePage);
    assert(in_ram == (available && expected + len <= size));
    if (in_ram) {
      assert(at == expected && s->ram_at == at && s->ram_len == len);
      assert(ranges.emplace(at, len).second);
    }
    live.push_back(s);
    for (auto* other : live) assert(find(other->id) == other);
  }
  for (auto* s : live) release(s);
  for (auto* s : retiring) release(s);
  assert(!g->first_ram && ranges.empty());
}
"""
        with tempfile.TemporaryDirectory() as folder:
            exe = Path(folder) / "surface-ram"
            subprocess.run([os.environ.get("CXX", "c++"), "-x", "c++", "-std=c++17",
                            "-O2", "-UNDEBUG", "-", "-o", str(exe)], input=code,
                           text=True, check=True, timeout=90)
            subprocess.run([exe], check=True, timeout=30)


if __name__ == "__main__":
    unittest.main()
