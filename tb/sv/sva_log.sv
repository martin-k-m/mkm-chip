// Counts which assertions failed and which covers were hit, by name.
package sva_log;
    int fails [string];
    int hits  [string];

    function automatic void fail(string name);
        if (fails.exists(name) == 0) begin
            fails[name] = 0;
            $display("FAIL %s, first at %0t ps", name, $time);
        end
        fails[name] = fails[name] + 1;
    endfunction

    function automatic void hit(string name);
        if (hits.exists(name) == 0) hits[name] = 0;
        hits[name] = hits[name] + 1;
    endfunction
endpackage
