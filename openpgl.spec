%define libname %mklibname openpgl
%define devname %mklibname -d openpgl

Summary:	Open Path Guiding Library
Name:		openpgl
Version:	0.7.1
Release:	3
Group:		Sciences/Mathematics
License:	Apache-2.0
URL:		https://github.com/OpenPathGuidingLibrary/openpgl
Source0:	https://github.com/RenderKit/openpgl/archive/v%{version}/%{name}-%{version}.tar.gz

BuildSystem:	cmake
BuildOption:	-DOPENPGL_BUILD_TOOLS:BOOL=ON
BuildOption:	-DOPENPGL_BUILD_CHECK_TOOL:BOOL=ON
%ifarch %{armx}
BuildOption:	-DOPENPGL_ISA_NEON:BOOL=ON
BuildOption:	-DOPENPGL_ISA_NEON2X:BOOL=ON
%else
BuildOption:	-DOPENPGL_ISA_SSE4:BOOL=ON
BuildOption:	-DOPENPGL_ISA_AVX2:BOOL=ON
BuildOption:	-DOPENPGL_ISA_AVX512:BOOL=OFF
%endif

BuildRequires:	pkgconfig(tbb)

Requires:	%{libname} = %{EVRD}

%description
OpenPGL implements path-guiding representations and training used to
importance-sample light transport. Blender Cycles uses it when
WITH_CYCLES_PATH_GUIDING is enabled.

%package -n %{libname}
Summary:	Shared library for %{name}
Group:		System/Libraries

%description -n %{libname}
The shared Open Path Guiding library.

%package -n %{devname}
Summary:	Development files for %{name}
Group:		Development/C++
Requires:	%{libname} = %{EVRD}
Requires:	pkgconfig(tbb)
Provides:	%{name}-devel = %{EVRD}

%description -n %{devname}
Headers and CMake config files for developing applications that use
OpenPGL.

%install -a
# cmake also dumps license/readme into %%{_docdir}/openpgl; %%doc/%%license own those.
rm -rf %{buildroot}%{_docdir}/openpgl

%pgo
# Train field update + lookup/sample (Cycles path-guiding hot path), then
# the official bench on the serialized field/samples the trainer wrote.
_b=_OMV_rpm_build
export LD_LIBRARY_PATH="$(find "$_b" -name 'libopenpgl.so*' -printf '%h\n' | sort -u | tr '\n' ':')${LD_LIBRARY_PATH:-}"
inc=
for d in openpgl/include "$_b/include" "$_b/openpgl/include" "$_b/openpgl/include/openpgl"; do
	[ -d "$d" ] && inc="$inc -I$d"
done
cat > pgo-train.cpp <<'EOF'
#include <openpgl/cpp/OpenPGL.h>
#include <cmath>
#include <iostream>
#include <random>
int main()
{
#if defined(__aarch64__) || defined(__ARM_NEON)
	openpgl::cpp::Device device(PGL_DEVICE_TYPE_CPU_4);
#else
	openpgl::cpp::Device device(PGL_DEVICE_TYPE_CPU_8);
#endif
	openpgl::cpp::FieldConfig cfg;
	cfg.Init(PGL_SPATIAL_STRUCTURE_KDTREE,
		 PGL_DIRECTIONAL_DISTRIBUTION_PARALLAX_AWARE_VMM, true, 4096);
	cfg.SetSpatialStructureArgMaxDepth(16);
	openpgl::cpp::Field field(&device, cfg);
	pgl_box3f bounds;
	pglBox3f(bounds, 0.f, 0.f, 0.f, 10.f, 10.f, 10.f);
	field.SetSceneBounds(bounds);
	std::mt19937 rng(1);
	std::uniform_real_distribution<float> u(0.f, 1.f);
	auto sphere = [&]() {
		float z = 1.f - 2.f * u(rng);
		float r = std::sqrt(std::max(0.f, 1.f - z * z));
		float phi = 6.28318530718f * u(rng);
		return pgl_vec3f{r * std::cos(phi), r * std::sin(phi), z};
	};
	openpgl::cpp::SampleStorage storage;
	storage.Reserve(80000, 20000);
	for (int i = 0; i < 80000; ++i) {
		openpgl::cpp::SampleData s{};
		s.position = {u(rng) * 10.f, u(rng) * 10.f, u(rng) * 10.f};
		s.direction = sphere();
		s.weight = 0.1f + u(rng) * 4.f;
		s.pdf = 0.05f + u(rng) * 0.3f;
		s.distance = 0.05f + u(rng) * 8.f;
		s.flags = (i % 19 == 0) ? openpgl::cpp::SampleData::EDirectLight : 0u;
		if (i % 5 == 0)
			s.flags |= openpgl::cpp::SampleData::EInsideVolume;
		storage.AddSample(s);
	}
	for (int iter = 0; iter < 3; ++iter)
		field.Update(storage);
	if (!field.Validate())
		return 1;
	storage.Store("pgo-samples.st");
	field.Store("pgo-field.gf");
	openpgl::cpp::SurfaceSamplingDistribution ssd(&field);
	openpgl::cpp::VolumeSamplingDistribution vsd(&field);
	for (int i = 0; i < 40000; ++i) {
		pgl_point3f p{u(rng) * 10.f, u(rng) * 10.f, u(rng) * 10.f};
		float s1 = u(rng);
		if (ssd.Init(&field, p, s1)) {
			pgl_point2f uv{u(rng), u(rng)};
			pgl_vec3f dir{};
			ssd.SamplePDF(uv, dir);
			ssd.PDF(dir);
			if (ssd.SupportsApplyCosineProduct()) {
				pgl_vec3f n{0.f, 0.f, 1.f};
				ssd.ApplyCosineProduct(n);
				ssd.SamplePDF(uv, dir);
			}
		}
		s1 = u(rng);
		if (vsd.Init(&field, p, s1)) {
			pgl_point2f uv{u(rng), u(rng)};
			pgl_vec3f dir{};
			vsd.SamplePDF(uv, dir);
			vsd.PDF(dir);
		}
	}
	std::cout << "openpgl pgo train: iteration=" << field.GetIteration()
		  << " surface=" << storage.GetSizeSurface()
		  << " volume=" << storage.GetSizeVolume() << "\n";
	return 0;
}
EOF
c++ -std=c++17 $CXXFLAGS $LDFLAGS $inc \
	pgo-train.cpp -L"$(find "$_b" -name 'libopenpgl.so' -printf '%h\n' | head -1)" \
	-lopenpgl -ltbb -o pgo-train
./pgo-train
bench=$(find "$_b" -type f -name openpgl_bench -perm -111 | head -1)
# Lookup/sample is already covered by pgo-train. benchLookUp aborts
# when TBB max_allowed_parallelism is left at 0.
if [ -n "$bench" ]; then
%ifarch aarch64 %{arm}
	dev=CPU_4
%else
	dev=CPU_8
%endif
	"$bench" -type initField -samples pgo-samples.st -field pgo-field2.gf -device $dev
fi

%files
%{_bindir}/openpgl_bench
%{_bindir}/openpgl_check
%{_bindir}/openpgl_debug

%files -n %{libname}
%license LICENSE.txt
%doc README.md CHANGELOG.md
%{_libdir}/libopenpgl.so.*

%files -n %{devname}
%{_includedir}/openpgl/
%{_libdir}/libopenpgl.so
%{_libdir}/cmake/openpgl*/
