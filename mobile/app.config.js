// Preview builds can be installed alongside the production app without
// replacing it or requiring access to the release signing key.
module.exports = ({ config }) => {
  if (process.env.SONICAM_VARIANT !== 'preview') return config;
  return {
    ...config,
    name: 'SonicAM Preview',
    android: { ...config.android, package: config.android.package + '.preview' },
  };
};
