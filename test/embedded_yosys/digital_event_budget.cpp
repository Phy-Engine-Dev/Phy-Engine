#include <phy_engine/circuits/circuit.h>

#include <cstddef>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>

int main()
{
    try
    {
        // Exercise the production limit without replacing it with a test-only
        // budget. Empty nodes isolate queue preservation from gate behavior.
        constexpr std::size_t event_count{10'000'001};
        auto nodes = std::make_unique<phy_engine::model::node_t[]>(event_count);
        phy_engine::circult circuit{};
        auto& pending = circuit.digital_update_tables.tables;
        for(std::size_t i{}; i < event_count; ++i)
        {
            pending.insert(pending.end(), &nodes[i]);
        }
        if(pending.size() != event_count)
        {
            throw std::runtime_error("budget fixture did not enqueue distinct nodes");
        }
        auto* const tail = *pending.rbegin();

        circuit.update_table_digital_clk();
        if(pending.size() != 1 || *pending.begin() != tail)
        {
            throw std::runtime_error("event budget discarded its unprocessed tail: pending=" +
                                     std::to_string(pending.size()));
        }
        if(!circuit.digital_update_tables.deferred_states.empty())
        {
            throw std::runtime_error("empty nodes unexpectedly deferred state publication");
        }

        circuit.update_table_digital_clk();
        if(!pending.empty())
        {
            throw std::runtime_error("next update did not consume the retained event");
        }
        std::cout << "Digital event budget PASS: 10,000,001 queued -> 1 retained -> 0 pending\n";
        return 0;
    }
    catch(std::exception const& error)
    {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
