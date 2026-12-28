# Native LEAN runtime

The source of the upstream launcher and import module is QuantConnect/Lean commit `78ec670f01303b9c2d6724b06af1033e3ceabbb3`. The Apache 2.0 license is bundled. See [upstream](upstream) and the [locked dependency graph](packages.lock.json). The NuGet engine is the execution core. DailyModels.cs contains local fee and fill extensions. No separate simulation engine is built.

Run `bash scripts/engine.sh` from the project root for a developer runtime, or `npm run package` for the app. Build dependencies are downloaded once. Run `bash scripts/verify.sh` to submit a single SPY acceptance job in an isolated database. The personal library is never used as the destination.
