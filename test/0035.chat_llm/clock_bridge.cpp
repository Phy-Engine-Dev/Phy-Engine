#include <phy_engine/circuits/circuit.h>
#include <phy_engine/model/models/generator/square.h>
#include <phy_engine/model/models/digital/logical/input.h>
#include <phy_engine/model/models/digital/logical/yes.h>
#include <phy_engine/model/models/digital/combinational/jk_ff.h>
#include <phy_engine/netlist/impl.h>

#include <cmath>
#include <iostream>
#include <stdexcept>

// The main SAV acceptance uses exact digital clock edges. This independent
// mixed-signal fixture proves the automatic clock's native source, threshold
// bridge and actual sequential load at the same catalog voltages/frequencies.
int main()
{
    try
    {
        using logic = phy_engine::model::digital_node_statement_t;
        unsigned samples{}, known_samples{}, rising_edges{};
        for(double frequency : {20.0, 2000.0, 20000.0})
        {
            phy_engine::circult circuit;
            circuit.set_analyze_type(phy_engine::analyze_type::TR);
            auto& setting = circuit.get_analyze_setting();
            setting.tr.t_step = 1.0 / frequency / 16.0;
            setting.tr.t_stop = setting.tr.t_step;
            auto& netlist = circuit.get_netlist();
            auto [source, source_pos] = add_model(netlist, phy_engine::model::square_gen{
                .Vh = 3.0, .Vl = 0.0, .freq = frequency, .duty = 0.5, .phase = 0.0});
            auto [bridge, bridge_pos] = add_model(netlist, phy_engine::model::YES{.Ll = 0.5, .Hl = 2.5});
            auto [one, one_pos] = add_model(netlist, phy_engine::model::INPUT{.outputA = logic::true_state});
            auto [toggle, toggle_pos] = add_model(netlist, phy_engine::model::JKFF{});
            auto& analog = create_node(netlist);
            auto& clock = create_node(netlist);
            auto& high = create_node(netlist);
            auto& q = create_node(netlist);
            add_to_node(netlist, *source, 0, analog);
            add_to_node(netlist, *source, 1, netlist.ground_node);
            add_to_node(netlist, *bridge, 0, analog);
            add_to_node(netlist, *bridge, 1, clock);
            add_to_node(netlist, *one, 0, high);
            add_to_node(netlist, *toggle, 0, high);
            add_to_node(netlist, *toggle, 1, high);
            add_to_node(netlist, *toggle, 2, clock);
            add_to_node(netlist, *toggle, 3, q);
            auto previous = logic::X;
            bool expected_q{};
            unsigned edges{};
            for(unsigned phase{}; phase < 512; ++phase)
            {
                if(!circuit.analyze()) { throw std::runtime_error("automatic clock analog solve failed"); }
                circuit.digital_clk();
                ++samples;
                double const voltage = analog.node_information.an.voltage.real();
                if(std::abs(voltage) > 1e-9 && std::abs(voltage - 3.0) > 1e-9)
                { throw std::runtime_error("square source did not produce 0/3 volts"); }
                auto const state = clock.node_information.dn.state;
                // The native threshold gate has its normal sub-nanosecond setup
                // delay. The first sample after a voltage edge may be X; the
                // following sample must have settled to the source voltage.
                if(state == logic::false_state || state == logic::true_state)
                {
                    ++known_samples;
                    bool const high_clock = state == logic::true_state;
                    if(high_clock != (voltage > 1.5))
                    { throw std::runtime_error("automatic clock digitizer reversed square source polarity"); }
                    if(previous == logic::false_state && state == logic::true_state)
                    { expected_q = !expected_q; ++edges; }
                    auto const actual_q = q.node_information.dn.state;
                    if(previous == logic::X)
                    { expected_q = actual_q == logic::true_state; }
                    if(actual_q != (expected_q ? logic::true_state : logic::false_state))
                    { throw std::runtime_error("automatic clock did not clock the real JK sequential load"); }
                    previous = state;
                }
            }
            if(edges < 30 || edges > 33)
            { throw std::runtime_error("automatic source did not generate the configured periodic clock"); }
            rising_edges += edges;
        }
        std::cout << "{\"passed\":true,\"frequencies_hz\":[20,2000,20000],\"samples\":" << samples
                  << ",\"known_threshold_samples\":" << known_samples << ",\"sequential_rising_edges\":" << rising_edges
                  << ",\"proof_scope\":\"Native ideal square source, catalog voltage thresholds, real JK load; complete chat SAV is independently validated with digital clock.\"}\n";
        return 0;
    }
    catch(std::exception const& error) { std::cerr << error.what() << '\n'; return 1; }
}
