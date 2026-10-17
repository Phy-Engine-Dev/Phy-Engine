include_guard(GLOBAL)

if(CMAKE_VERSION VERSION_LESS 3.28)
    message(FATAL_ERROR "Embedded Yosys requires CMake 3.28 or newer")
endif()

include(ExternalProject)
find_package(Python3 REQUIRED COMPONENTS Interpreter)
find_package(Threads REQUIRED)

get_filename_component(_phy_yosys_repo "${CMAKE_CURRENT_LIST_DIR}/.." ABSOLUTE)
set(PHY_ENGINE_YOSYS_SOURCE_DIR "${_phy_yosys_repo}/third-parties/yosys" CACHE PATH "Vendored Yosys source")
set(PHY_ENGINE_YOSYS_TOOLS_ROOT "" CACHE PATH "Optional root containing isolated usr/bin/{flex,bison,m4}")
set(PHY_ENGINE_YOSYS_BUILD_JOBS 8 CACHE STRING "Maximum parallel jobs for embedded Yosys")
set(_phy_yosys_build "${CMAKE_BINARY_DIR}/embedded-yosys")
set(_phy_yosys_generated "${CMAKE_BINARY_DIR}/generated")

if(NOT EXISTS "${PHY_ENGINE_YOSYS_SOURCE_DIR}/CMakeLists.txt")
    message(FATAL_ERROR "Vendored Yosys source is missing: ${PHY_ENGINE_YOSYS_SOURCE_DIR}")
endif()

set(_phy_yosys_env)
set(_phy_yosys_tool_args)
if(PHY_ENGINE_YOSYS_TOOLS_ROOT)
    foreach(_phy_tool flex bison m4)
        if(NOT EXISTS "${PHY_ENGINE_YOSYS_TOOLS_ROOT}/usr/bin/${_phy_tool}")
            message(FATAL_ERROR "Missing isolated Yosys build tool: ${PHY_ENGINE_YOSYS_TOOLS_ROOT}/usr/bin/${_phy_tool}")
        endif()
    endforeach()
    list(APPEND _phy_yosys_env
        "PATH=${PHY_ENGINE_YOSYS_TOOLS_ROOT}/usr/bin:$ENV{PATH}"
        "BISON_PKGDATADIR=${PHY_ENGINE_YOSYS_TOOLS_ROOT}/usr/share/bison"
        "M4=${PHY_ENGINE_YOSYS_TOOLS_ROOT}/usr/bin/m4"
    )
    list(APPEND _phy_yosys_tool_args
        "-DFLEX_EXECUTABLE:FILEPATH=${PHY_ENGINE_YOSYS_TOOLS_ROOT}/usr/bin/flex"
        "-DBISON_EXECUTABLE:FILEPATH=${PHY_ENGINE_YOSYS_TOOLS_ROOT}/usr/bin/bison"
    )
endif()

set(_phy_yosys_cmake_args
    "-DCMAKE_C_COMPILER:FILEPATH=${CMAKE_C_COMPILER}"
    "-DCMAKE_CXX_COMPILER:FILEPATH=${CMAKE_CXX_COMPILER}"
    "-DCMAKE_BUILD_TYPE:STRING=Release"
    "-DBUILD_SHARED_LIBS:BOOL=OFF"
    "-DYOSYS_COMPONENTS:STRING=read_verilog|synth|write_verilog|write_json|dffunmap|design|opt_clean|check"
    "-DYOSYS_ABC_EXECUTABLE:FILEPATH=INTEGRATED-NOTFOUND"
    "-DYOSYS_SKIP_ABC_SUBMODULE_CHECK:BOOL=ON"
    "-DCMAKE_DISABLE_FIND_PACKAGE_Git:BOOL=ON"
    "-DYOSYS_CHECKOUT_INFO:STRING=37f25dae90177888ac89573be92c3826da71f26e"
    "-DYOSYS_ENABLE_UNIT_TESTS:BOOL=OFF"
    "-DYOSYS_ENABLE_FUNCTIONAL_TESTS:BOOL=OFF"
    "-DYOSYS_INSTALL_DRIVER:BOOL=OFF"
    "-DYOSYS_INSTALL_LIBRARY:BOOL=OFF"
    "-DYOSYS_WITHOUT_SLANG:BOOL=ON"
    "-DYOSYS_WITHOUT_TCL:BOOL=ON"
    "-DYOSYS_WITHOUT_LIBFFI:BOOL=ON"
    "-DYOSYS_WITHOUT_READLINE:BOOL=ON"
    "-DYOSYS_WITHOUT_EDITLINE:BOOL=ON"
    "-DYOSYS_WITHOUT_ZLIB:BOOL=ON"
    "-DYOSYS_WITH_PYTHON:BOOL=OFF"
    "-DYOSYS_USE_BUNDLED_LIBS:BOOL=ON"
    "-DFMT_INSTALL:BOOL=OFF"
    "-DPython3_EXECUTABLE:FILEPATH=${Python3_EXECUTABLE}"
    ${_phy_yosys_tool_args}
)
if(CMAKE_MAKE_PROGRAM)
    list(APPEND _phy_yosys_cmake_args "-DCMAKE_MAKE_PROGRAM:FILEPATH=${CMAKE_MAKE_PROGRAM}")
endif()

set(_phy_yosys_archive "${_phy_yosys_build}/libyosys${CMAKE_STATIC_LIBRARY_SUFFIX}")
set(_phy_yosys_abc_archive "${_phy_yosys_build}/libyosys-abc${CMAKE_STATIC_LIBRARY_SUFFIX}")
set(_phy_yosys_fmt_archive "${_phy_yosys_build}/_deps/fmt-build/${CMAKE_STATIC_LIBRARY_PREFIX}fmt${CMAKE_STATIC_LIBRARY_SUFFIX}")
ExternalProject_Add(phy_yosys_build
    SOURCE_DIR "${PHY_ENGINE_YOSYS_SOURCE_DIR}"
    BINARY_DIR "${_phy_yosys_build}"
    DOWNLOAD_COMMAND ""
    UPDATE_COMMAND ""
    LIST_SEPARATOR "|"
    CONFIGURE_COMMAND
        "${CMAKE_COMMAND}" -E env ${_phy_yosys_env}
        "${CMAKE_COMMAND}" -S "${PHY_ENGINE_YOSYS_SOURCE_DIR}" -B "${_phy_yosys_build}"
        -G "${CMAKE_GENERATOR}" ${_phy_yosys_cmake_args}
    BUILD_COMMAND
        "${CMAKE_COMMAND}" -E env ${_phy_yosys_env}
        "${CMAKE_COMMAND}" --build "${_phy_yosys_build}"
        --parallel "${PHY_ENGINE_YOSYS_BUILD_JOBS}" --target libyosys fmt
    INSTALL_COMMAND ""
    BUILD_ALWAYS TRUE
    BUILD_BYPRODUCTS "${_phy_yosys_archive}" "${_phy_yosys_abc_archive}" "${_phy_yosys_fmt_archive}"
    USES_TERMINAL_CONFIGURE TRUE
    USES_TERMINAL_BUILD TRUE
)

file(MAKE_DIRECTORY "${_phy_yosys_build}" "${_phy_yosys_generated}")
add_library(phy_yosys_archive STATIC IMPORTED GLOBAL)
set_target_properties(phy_yosys_archive PROPERTIES IMPORTED_LOCATION "${_phy_yosys_archive}")
add_library(phy_yosys_abc_archive STATIC IMPORTED GLOBAL)
set_target_properties(phy_yosys_abc_archive PROPERTIES IMPORTED_LOCATION "${_phy_yosys_abc_archive}")
add_library(phy_yosys_fmt_archive STATIC IMPORTED GLOBAL)
set_target_properties(phy_yosys_fmt_archive PROPERTIES IMPORTED_LOCATION "${_phy_yosys_fmt_archive}")

set(PHY_ENGINE_EMBEDDED_YOSYS_TECHMAP_HEADER "${_phy_yosys_generated}/embedded_yosys_techmap.h")
add_custom_command(
    OUTPUT "${PHY_ENGINE_EMBEDDED_YOSYS_TECHMAP_HEADER}"
    COMMAND "${Python3_EXECUTABLE}" "${_phy_yosys_repo}/scripts/embed_yosys_techmap.py"
        --source "${PHY_ENGINE_YOSYS_SOURCE_DIR}/techlibs/common/techmap.v"
        --physicslab-source "${_phy_yosys_repo}/src/physicslab_techmap.v"
        --physicslab-genlib-source "${_phy_yosys_repo}/src/physicslab.genlib"
        --output "${PHY_ENGINE_EMBEDDED_YOSYS_TECHMAP_HEADER}"
    DEPENDS "${_phy_yosys_repo}/scripts/embed_yosys_techmap.py"
        "${PHY_ENGINE_YOSYS_SOURCE_DIR}/techlibs/common/techmap.v"
        "${_phy_yosys_repo}/src/physicslab_techmap.v"
        "${_phy_yosys_repo}/src/physicslab.genlib"
    VERBATIM
)
add_custom_target(phy_yosys_resources DEPENDS "${PHY_ENGINE_EMBEDDED_YOSYS_TECHMAP_HEADER}")

add_library(phy_embedded_yosys INTERFACE)
add_dependencies(phy_embedded_yosys phy_yosys_build phy_yosys_resources)
target_compile_definitions(phy_embedded_yosys INTERFACE _YOSYS_ YOSYS_LINK_ABC)
target_compile_features(phy_embedded_yosys INTERFACE cxx_std_20)
target_include_directories(phy_embedded_yosys SYSTEM INTERFACE
    "${PHY_ENGINE_YOSYS_SOURCE_DIR}" "${_phy_yosys_build}" "${_phy_yosys_generated}"
)
# Passes register via static constructors; all libyosys objects must survive archive linking.
target_link_libraries(phy_embedded_yosys INTERFACE
    "$<LINK_LIBRARY:WHOLE_ARCHIVE,phy_yosys_archive>"
    phy_yosys_abc_archive phy_yosys_fmt_archive Threads::Threads ${CMAKE_DL_LIBS}
)
