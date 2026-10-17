#pragma once
#include <cstddef>

namespace Yosys::RTLIL { struct Design; }

struct physicslab_extract_stats
{
    std::size_t full_adders{}, half_adders{}, removed_models{}, inserted_models{};
    std::size_t full_subtractors{}, half_subtractors{};
};

// Exact, bounded binary truth cuts on the already synthesized Yosys design.
// Only combinational gates change; a rewrite must reduce real PL element cost.
physicslab_extract_stats extract_physicslab_cells(Yosys::RTLIL::Design& design);
